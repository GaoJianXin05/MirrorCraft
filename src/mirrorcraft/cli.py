"""``mirrorcraft`` command line."""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import sys
import time
from collections.abc import Callable
from functools import wraps
from pathlib import Path
from typing import Any, TypeVar

import click
import yaml

from mirrorcraft import __version__
from mirrorcraft.core.config import MirrorCraftConfig, load_config, load_dotenv
from mirrorcraft.core.errors import JarNotFound, MirrorCraftError
from mirrorcraft.env.body import Body
from mirrorcraft.env.client import EnvClient, EnvError
from mirrorcraft.env.script import Script, fill_placeholders, run_script
from mirrorcraft.env.skills import default_spec, parse_command
from mirrorcraft.server.instance import ServerInstance
from mirrorcraft.server.jar import fetch_server_jar, resolve_jar, server_download_info

F = TypeVar("F", bound=Callable[..., Any])


def _friendly_errors(fn: F) -> F:
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except MirrorCraftError as exc:
            raise click.ClickException(str(exc)) from exc

    return wrapper  # type: ignore[return-value]


def _config(ctx: click.Context) -> MirrorCraftConfig:
    obj = ctx.find_root().obj
    if "config" not in obj:
        obj["config"] = load_config(obj["files"], obj["overrides"])
    return obj["config"]


@click.group()
@click.version_option(__version__, prog_name="mirrorcraft")
@click.option(
    "-c",
    "--config",
    "files",
    multiple=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Config file (YAML). Repeat to layer several; later files win.",
)
@click.option("--set", "overrides", multiple=True, metavar="KEY=VALUE", help="Override one config value, e.g. --set llm.temperature=0")
@click.pass_context
def main(ctx: click.Context, files: tuple[Path, ...], overrides: tuple[str, ...]) -> None:
    """Build and run paired Vanilla/Mirror Minecraft benchmarks."""
    load_dotenv(Path.cwd() / ".env")
    ctx.obj = {"files": list(files), "overrides": list(overrides)}


# --------------------------------------------------------------------------- doctor


def _probe_version(cmd: list[str]) -> str | None:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (out.stdout or "") + (out.stderr or "")


@main.command()
@click.pass_context
@_friendly_errors
def doctor(ctx: click.Context) -> None:
    """Check that Java, Node, the env package and the server jar are ready."""
    cfg = _config(ctx)
    failures = 0

    def report(level: str, what: str, detail: str) -> None:
        nonlocal failures
        failures += level == "fail"
        click.echo(f"[{level:>4}] {what}: {detail}")

    report("ok", "python", sys.version.split()[0])

    java_out = _probe_version([cfg.minecraft.java, "-version"])
    match = re.search(r'version "(\d+)(?:\.(\d+))?', java_out or "")
    if not match:
        report("fail", "java", f"{cfg.minecraft.java!r} not found (Minecraft 1.18+ servers need Java 17+)")
    else:
        major = int(match.group(1)) if match.group(1) != "1" else int(match.group(2) or 0)
        report("ok" if major >= 17 else "fail", "java", f"major version {major} (need >= 17)")

    node_out = _probe_version([cfg.env.node, "--version"])
    match = re.search(r"v(\d+)\.", node_out or "")
    if not match:
        report("fail", "node", f"{cfg.env.node!r} not found (need Node >= 18)")
    else:
        major = int(match.group(1))
        report("ok" if major >= 18 else "fail", "node", f"{node_out.strip()} (need >= 18)")
        try:
            with EnvClient.from_config(cfg, default_timeout_s=20) as env:
                info = env.call("ping")
            if info.get("mineflayer"):
                report("ok", "env", f"{info['name']} {info['version']}, mineflayer installed")
            else:
                report("warn", "env", "mineflayer not installed: run `npm install` in env/")
        except (MirrorCraftError, EnvError) as exc:
            report("fail", "env", str(exc))

    try:
        report("ok", "server jar", str(resolve_jar(cfg)))
    except JarNotFound as exc:
        report("warn", "server jar", str(exc))

    if cfg.minecraft.accept_eula:
        report("ok", "eula", "accepted via minecraft.accept_eula")
    else:
        report("warn", "eula", "not accepted; read https://aka.ms/MinecraftEULA, then set minecraft.accept_eula: true")

    if failures:
        raise click.exceptions.Exit(1)


# --------------------------------------------------------------------------- config


@main.group("config")
def config_group() -> None:
    """Inspect the resolved configuration."""


@config_group.command("show")
@click.pass_context
@_friendly_errors
def config_show(ctx: click.Context) -> None:
    """Print the fully resolved configuration (secrets masked)."""
    click.echo(yaml.safe_dump(_config(ctx).redacted(), sort_keys=False, allow_unicode=True), nl=False)


# --------------------------------------------------------------------------- server


@main.group()
def server() -> None:
    """Manage headless Minecraft servers."""


@server.command("fetch")
@click.option("--version", "version", default=None, help="Minecraft version id (default: minecraft.version).")
@click.pass_context
@_friendly_errors
def server_fetch(ctx: click.Context, version: str | None) -> None:
    """Download the official server jar from Mojang and verify its SHA-1."""
    cfg = _config(ctx)
    version = version or cfg.minecraft.version
    info = server_download_info(version)
    size = f"{info['size'] / 1e6:.1f} MB" if info.get("size") else "unknown size"
    click.echo(f"Downloading Minecraft {version} server ({size}) from {info['url']}")
    path = fetch_server_jar(version, cfg.minecraft.cache_dir)
    click.echo(f"Saved and verified: {path}")


_world_option = click.option(
    "--world",
    "world",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    default=None,
    help="World template directory to copy (default: generate a new world).",
)
_datapack_option = click.option(
    "--datapack",
    "datapacks",
    multiple=True,
    type=click.Path(exists=True, path_type=Path),
    help="Datapack (.zip or directory) to install. Repeatable.",
)


def _instance(cfg: MirrorCraftConfig, world: Path | None, datapacks: tuple[Path, ...]) -> ServerInstance:
    return ServerInstance.create(cfg, world_template=world, datapacks=list(datapacks))


@server.command("up")
@_world_option
@_datapack_option
@click.option("--duration", type=float, default=None, help="Stop after this many seconds (default: until Ctrl+C).")
@click.pass_context
@_friendly_errors
def server_up(ctx: click.Context, world: Path | None, datapacks: tuple[Path, ...], duration: float | None) -> None:
    """Start a managed server with the configured controls and keep it running."""
    cfg = _config(ctx)
    with _instance(cfg, world, datapacks) as srv:
        srv.apply_world_controls()
        click.echo(f"Server ready on {srv.host}:{srv.server_port} (RCON {srv.rcon_port}); instance {srv.instance_dir}")
        click.echo(f"Enabled datapacks: {', '.join(srv.enabled_datapacks())}")
        click.echo("Press Ctrl+C to stop." if duration is None else f"Stopping in {duration:.0f}s.")
        end = None if duration is None else time.monotonic() + duration
        try:
            while srv.running and (end is None or time.monotonic() < end):
                time.sleep(0.5)
        except KeyboardInterrupt:
            click.echo("Stopping...")


@server.command("exec", context_settings={"ignore_unknown_options": True})
@_world_option
@_datapack_option
@click.argument("command", nargs=-1, type=click.UNPROCESSED, required=True)
@click.pass_context
@_friendly_errors
def server_exec(ctx: click.Context, world: Path | None, datapacks: tuple[Path, ...], command: tuple[str, ...]) -> None:
    """Start a server, run COMMAND against it, then stop it.

    {host} and {port} in COMMAND are replaced, e.g.:

        mirrorcraft server exec -- node my_agent.js --host {host} --port {port}
    """
    cfg = _config(ctx)
    with _instance(cfg, world, datapacks) as srv:
        srv.apply_world_controls()
        args = [a.replace("{host}", srv.host).replace("{port}", str(srv.server_port)) for a in command]
        click.echo(f"Server ready on {srv.host}:{srv.server_port}; running: {' '.join(args)}")
        code = subprocess.call(args)
    raise click.exceptions.Exit(code)


@server.command("smoke")
@_world_option
@_datapack_option
@click.pass_context
@_friendly_errors
def server_smoke(ctx: click.Context, world: Path | None, datapacks: tuple[Path, ...]) -> None:
    """End-to-end check: start a server, join with the env body, apply controls, query it, stop."""
    cfg = _config(ctx)
    name = cfg.env.username
    with _instance(cfg, world, datapacks) as srv:
        click.echo(f"[1/5] server ready on {srv.host}:{srv.server_port}")
        srv.apply_world_controls()
        click.echo(f"[2/5] world controls applied; datapacks: {', '.join(srv.enabled_datapacks())}")
        with EnvClient.from_config(cfg) as env:
            info = env.call("ping")
            if not info.get("mineflayer"):
                raise click.ClickException("mineflayer is not installed: run `npm install` in env/")
            joined = env.call(
                "connect",
                {
                    "host": srv.host,
                    "port": srv.server_port,
                    "username": name,
                    "version": cfg.minecraft.version,
                    "timeoutMs": int(cfg.env.connect_timeout_s * 1000),
                },
                timeout=cfg.env.connect_timeout_s + 10,
            )
            srv.wait_for_player(name)
            click.echo(f"[3/5] {joined['username']} joined (protocol {joined['version']})")
            srv.apply_player_controls(name)
            time.sleep(1.0)
            obs = env.call("observe")
            click.echo(f"[4/5] observation: {obs}")
            stone = srv.has_advancement(name, "minecraft:story/mine_stone")
            click.echo(f"[5/5] server-verified advancement story/mine_stone = {stone}")
            env.call("close")
    click.echo("Smoke test passed.")


# ---------------------------------------------------------------------------- env


@main.group()
def env() -> None:
    """Drive the Node body directly: inspect options, a REPL, scripted checks."""


@contextlib.contextmanager
def _body_session(cfg: MirrorCraftConfig, world: Path | None, datapacks: tuple[Path, ...]):  # type: ignore[no-untyped-def]
    """Managed server + connected body with world and player controls applied."""
    name = cfg.env.username
    with _instance(cfg, world, datapacks) as srv:
        srv.apply_world_controls()
        with Body(cfg) as body:
            body.connect(srv.host, srv.server_port)
            srv.wait_for_player(name)
            srv.apply_player_controls(name)
            time.sleep(1.0)
            yield srv, body


@env.command("options")
@click.pass_context
@_friendly_errors
def env_options(ctx: click.Context) -> None:
    """Show the body options (defaults merged with `env.body` from the config)."""
    cfg = _config(ctx)
    with EnvClient.from_config(cfg, default_timeout_s=20) as client:
        defaults = client.call("options")
    unknown = sorted(set(cfg.env.body) - set(defaults))
    merged = {**defaults, **cfg.env.body}
    for key in sorted(merged):
        mark = "*" if key in cfg.env.body else " "
        click.echo(f"{mark} {key} = {json.dumps(merged[key])}")
    if unknown:
        raise click.ClickException(f"unknown env.body option(s): {', '.join(unknown)}")


@env.command("skills")
def env_skills() -> None:
    """List the skills and result statuses the body understands."""
    spec = default_spec()
    click.echo(spec.describe())
    click.echo("\nstatuses:")
    click.echo(spec.describe_statuses())


_REPL_HELP = """commands:
  <skill> key=value ...      run a skill (values may be JSON, e.g. grid='[["oak_log"]]')
  {"skill": ..., "args": {}} run a skill given as JSON
  /<server command>          run a server command via RCON ({player}, {x}, {y+1}, ... allowed)
  obs | inv | skills | help | quit"""


@env.command("repl")
@_world_option
@_datapack_option
@click.pass_context
@_friendly_errors
def env_repl(ctx: click.Context, world: Path | None, datapacks: tuple[Path, ...]) -> None:
    """Start a server, join with the body and run skills interactively."""
    cfg = _config(ctx)
    spec = default_spec()
    with _body_session(cfg, world, datapacks) as (srv, body):
        click.echo(f"Body joined {srv.host}:{srv.server_port} as {cfg.env.username}. Type 'help'.")
        while True:
            try:
                line = input("mc> ").strip()
            except (EOFError, KeyboardInterrupt):
                click.echo()
                break
            if not line:
                continue
            if line in {"quit", "exit"}:
                break
            try:
                if line in {"help", "?"}:
                    click.echo(_REPL_HELP)
                elif line == "skills":
                    click.echo(spec.describe())
                elif line == "obs":
                    click.echo(json.dumps(body.observe().model_dump(), indent=2))
                elif line == "inv":
                    click.echo(json.dumps(body.inventory()))
                elif line.startswith("/"):
                    pos = body.observe().position
                    block = (int(pos.x // 1), int(pos.y // 1), int(pos.z // 1))
                    click.echo(srv.command(fill_placeholders(line[1:], cfg.env.username, block)) or "(no reply)")
                else:
                    skill, args = parse_command(line)
                    result = body.act(skill, args)
                    click.echo(result.summary())
                    if result.details:
                        click.echo(f"  details: {json.dumps(result.details)}")
            except (ValueError, json.JSONDecodeError) as exc:
                click.echo(f"error: {exc}")


@env.command("run")
@_world_option
@_datapack_option
@click.argument("script", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--json-out", type=click.Path(dir_okay=False, path_type=Path), help="Write step outcomes as JSON.")
@click.pass_context
@_friendly_errors
def env_run(ctx: click.Context, world: Path | None, datapacks: tuple[Path, ...], script: Path, json_out: Path | None) -> None:
    """Run a step script (server commands, skills, expectations) and report each step."""
    cfg = _config(ctx)
    plan = Script.load(script)
    with _body_session(cfg, world, datapacks) as (srv, body):
        outcomes = run_script(plan, body, srv, cfg.env.username)
    for outcome in outcomes:
        click.echo(outcome.line())
    if json_out:
        json_out.write_text(
            json.dumps(
                [
                    {
                        "step": o.index + 1,
                        "label": o.label,
                        "passed": o.passed,
                        "problems": o.problems,
                        "result": o.result.model_dump() if o.result else None,
                        "reply": o.reply,
                        "observation": o.observation,
                    }
                    for o in outcomes
                ],
                indent=2,
            ),
            encoding="utf-8",
        )
    failed = sum(not o.passed for o in outcomes)
    click.echo(f"{len(outcomes) - failed}/{len(outcomes)} steps passed")
    if failed:
        raise click.exceptions.Exit(1)


# --------------------------------------------------------------------------- rules


@main.group()
def rules() -> None:
    """Rule operators, manifests, compilation and static checks."""


@rules.command("vanilla")
@click.option("--force", is_flag=True, help="Re-run the data generator even if a cache exists.")
@click.pass_context
@_friendly_errors
def rules_vanilla(ctx: click.Context, force: bool) -> None:
    """Extract recipes, loot tables, tags and advancements from the server jar (once per version)."""
    from mirrorcraft.rules.vanilla import VanillaData, extract_vanilla

    cfg = _config(ctx)
    t0 = time.monotonic()
    root = extract_vanilla(cfg, force=force)
    v = VanillaData(root)
    click.echo(
        f"vanilla {v.version} (pack format {v.pack_format}) at {root}: {len(v.recipes)} recipes, "
        f"{len(v.loot_tables)} loot tables, {len(v.advancements)} advancements ({time.monotonic() - t0:.1f}s)"
    )


def _vanilla(cfg: MirrorCraftConfig):  # type: ignore[no-untyped-def]
    from mirrorcraft.rules.vanilla import VanillaData

    return VanillaData.for_config(cfg)


@rules.command("ops")
@click.option("--json", "as_json", is_flag=True, help="Print parameter schemas as JSON.")
def rules_ops(as_json: bool) -> None:
    """List rule operators and their parameters."""
    from mirrorcraft.rules.operators import OPERATORS, get_operator

    ops = {n: get_operator(n) for n in OPERATORS.names()}
    if as_json:
        click.echo(json.dumps({n: {"target": o.target_kind, "summary": o.summary, "params": o.params_schema()} for n, o in ops.items()}, indent=2))
        return
    for name, op in ops.items():
        click.echo(f"{name:18s} [{op.target_kind}] {op.summary}")
        click.echo(f"{'':18s} params: {op.signature()}")
        if op.example:
            click.echo(f"{'':18s} example: {json.dumps(op.example)}")


def _task_option(fn: F) -> F:
    return click.option("--tasks", default=None, help="Comma-separated task ids (default: suite.tasks / the manifest's).")(fn)


def _task_ids(cfg: MirrorCraftConfig, tasks: str | None) -> list[str]:
    ids = [t.strip() for t in tasks.split(",") if t.strip()] if tasks else list(cfg.suite.tasks)
    known = cfg.task_specs()
    unknown = [t for t in ids if t not in known]
    if unknown:
        raise click.ClickException(f"unknown tasks {unknown}; known: {', '.join(sorted(known))}")
    return ids


@rules.command("catalog")
@_task_option
@click.option("--json", "as_json", is_flag=True)
@click.pass_context
@_friendly_errors
def rules_catalog(ctx: click.Context, tasks: str | None, as_json: bool) -> None:
    """Editable targets on the selected tasks' Vanilla routes, with the operators that apply."""
    from mirrorcraft.design.context import DesignContext

    cfg = _config(ctx)
    dctx = DesignContext(cfg, tasks=_task_ids(cfg, tasks))
    if as_json:
        click.echo(dctx.catalog.model_dump_json(indent=2))
    else:
        click.echo(dctx.catalog.render())


def _load_pack_or_manifest(path: Path):  # type: ignore[no-untyped-def]
    """(manifest or None, pack files dict or None) from a manifest file, zip or directory."""
    from mirrorcraft.core.packing import read_directory, read_zip
    from mirrorcraft.rules.manifest import RuleManifest

    if path.is_dir():
        return None, read_directory(path)
    if path.suffix == ".zip":
        return None, read_zip(path)
    return RuleManifest.load(path), None


@rules.command("check")
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@_task_option
@click.option("--json", "as_json", is_flag=True, help="Print the full static report as JSON.")
@click.pass_context
@_friendly_errors
def rules_check(ctx: click.Context, path: Path, tasks: str | None, as_json: bool) -> None:
    """Statically check a manifest, datapack zip or datapack directory against Vanilla."""
    from mirrorcraft.design.context import DesignContext, Evaluation
    from mirrorcraft.rules.analyze import analyze
    from mirrorcraft.rules.view import DataView, PackFiles

    cfg = _config(ctx)
    manifest, files = _load_pack_or_manifest(path)
    ids = _task_ids(cfg, tasks) if tasks or manifest is None or not manifest.selected_tasks else manifest.selected_tasks
    dctx = DesignContext(cfg, tasks=ids)
    if manifest is not None:
        if tasks:
            manifest = manifest.model_copy(update={"selected_tasks": ids})
        ev = dctx.evaluate(manifest)
    else:
        mirror = DataView(dctx.vanilla, PackFiles(files))
        report = analyze(dctx.view, mirror, cfg.rules.world, dctx.tasks, dctx.policy, vanilla_graph=dctx.graph)
        ev = Evaluation(manifest=None, report=report)  # type: ignore[arg-type]
    if ev.compile_errors:
        raise click.ClickException("does not compile:\n  - " + "\n  - ".join(ev.compile_errors))
    assert ev.report is not None
    click.echo(ev.report.model_dump_json(indent=2) if as_json else ev.report.summary())
    if not ev.report.ok:
        raise click.exceptions.Exit(1)


@rules.command("compile")
@click.argument("manifest_path", metavar="MANIFEST", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--out", "out_dir", type=click.Path(file_okay=False, path_type=Path), default=None,
              help="Output directory (default: runs/rules/<manifest id>).")
@click.option("--allow-fail", is_flag=True, help="Write the pack even if static analysis fails.")
@click.pass_context
@_friendly_errors
def rules_compile(ctx: click.Context, manifest_path: Path, out_dir: Path | None, allow_fail: bool) -> None:
    """Compile a manifest into pack.zip with its report.json and sheet.md."""
    from mirrorcraft.design.context import DesignContext
    from mirrorcraft.design.suite import write_mirror
    from mirrorcraft.rules.manifest import RuleManifest

    cfg = _config(ctx)
    manifest = RuleManifest.load(manifest_path)
    dctx = DesignContext(cfg, tasks=manifest.selected_tasks or None)
    ev = dctx.evaluate(manifest)
    if ev.compile_errors:
        raise click.ClickException("does not compile:\n  - " + "\n  - ".join(ev.compile_errors))
    assert ev.report is not None
    click.echo(ev.report.summary())
    if not ev.report.ok and not allow_fail:
        raise click.ClickException("static analysis failed; fix the manifest or pass --allow-fail")
    out = out_dir or Path("runs/rules") / manifest.id
    row = write_mirror(out, ev)
    click.echo(f"wrote {out / 'pack.zip'} (sha256 {row['pack_sha256'][:16]}...), report.json, sheet.md")


# --------------------------------------------------------------------------- suites


@main.group()
def suite() -> None:
    """Generate, inspect and verify batches of Mirror rule packs."""


@suite.command("build")
@click.option("--designer", default=None, help="Designer name (default: suite.designer).")
@click.option("--mirrors", type=int, default=None, help="Number of Mirrors (default: suite.mirrors).")
@click.option("--fresh", is_flag=True, help="Redesign every Mirror instead of keeping existing ones.")
@click.pass_context
@_friendly_errors
def suite_build(ctx: click.Context, designer: str | None, mirrors: int | None, fresh: bool) -> None:
    """Design, check, compile and freeze a suite of Mirrors (resumable)."""
    import mirrorcraft.design  # noqa: F401  (registers built-in designers)
    from mirrorcraft.design.suite import build_suite

    cfg = _config(ctx)
    t0 = time.monotonic()
    res = build_suite(cfg, designer=designer, count=mirrors, resume=not fresh,
                      progress=lambda m: click.echo(f"[{time.monotonic() - t0:6.1f}s] {m}"))
    click.echo(f"suite {cfg.suite.id}: {len(res.created)} created, {len(res.kept)} kept, {len(res.failed)} failed -> {res.root}")
    if res.failed:
        raise click.exceptions.Exit(1)


@suite.command("add")
@click.argument("manifests", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--replace", is_flag=True, help="Overwrite a Mirror with the same id.")
@click.pass_context
@_friendly_errors
def suite_add(ctx: click.Context, manifests: tuple[Path, ...], replace: bool) -> None:
    """Add hand-written manifests to the suite (static-only acceptance), then refresh the index."""
    from mirrorcraft.design.context import DesignContext
    from mirrorcraft.design.suite import finalize_suite, write_mirror
    from mirrorcraft.rules.manifest import RuleManifest

    cfg = _config(ctx)
    root = Path(cfg.suite.output_dir) / cfg.suite.id
    dctx = DesignContext(cfg)
    failed = 0
    for path in manifests:
        manifest = RuleManifest.load(path)
        manifest.provenance.setdefault("designer", "manual")
        manifest.provenance.setdefault("source", path.as_posix())
        mdir = root / "mirrors" / manifest.id
        if (mdir / "manifest.json").exists() and not replace:
            click.echo(f"{manifest.id}: exists (use --replace)")
            continue
        ev = dctx.evaluate(manifest)
        if not ev.ok:
            failed += 1
            detail = ev.compile_errors or (ev.report.hard_failures if ev.report else [])
            click.echo(f"{manifest.id}: REJECTED\n  - " + "\n  - ".join(detail))
            continue
        row = write_mirror(mdir, ev)
        warn = f", {len(ev.report.warnings)} warnings" if ev.report and ev.report.warnings else ""
        click.echo(f"{manifest.id}: added ({len(manifest.changes)} rules, pack {row['pack_sha256'][:12]}{warn})")
    rows = finalize_suite(root)
    click.echo(f"suite {cfg.suite.id}: {len(rows)} mirrors indexed -> {root}")
    if failed:
        raise click.exceptions.Exit(1)


@suite.command("index")
@click.pass_context
@_friendly_errors
def suite_index(ctx: click.Context) -> None:
    """Rebuild index.json and suite.lock.json from the Mirrors on disk (no designing)."""
    from mirrorcraft.design.suite import finalize_suite

    cfg = _config(ctx)
    root = Path(cfg.suite.output_dir) / cfg.suite.id
    rows = finalize_suite(root)
    click.echo(f"suite {cfg.suite.id}: {len(rows)} mirrors indexed -> {root}")


@suite.command("validate")
@click.argument("root", required=False, type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--mirror", "mirror_ids", multiple=True, help="Validate only these Mirrors (repeatable).")
@click.option("--plan", is_flag=True, help="Print probes, predictions and simulated routes; start no server.")
@click.option("--no-routes", is_flag=True, help="Skip the scripted task routes (probes and checks only).")
@click.pass_context
@_friendly_errors
def suite_validate(ctx: click.Context, root: Path | None, mirror_ids: tuple[str, ...], plan: bool, no_routes: bool) -> None:
    """Validate Mirrors on a real server: loading, predicted outcomes, paired controls, task routes, isolation.

    Starts one Vanilla server and one server per Mirror (superflat by default; see the
    `validation` config section) and writes mirrors/<id>/validation.json. Needs the server jar,
    Node with env/node_modules, and minecraft.accept_eula. Expect several minutes per Mirror.
    """
    from mirrorcraft.validate.suite import plan_lines, plan_mirrors, validate_suite

    cfg = _config(ctx)
    if no_routes:
        cfg = cfg.model_copy(update={"validation": cfg.validation.model_copy(update={"routes": False})})
    root = root or Path(cfg.suite.output_dir) / cfg.suite.id
    if not (root / "index.json").is_file():
        raise click.ClickException(f"no suite at {root} (create it with `suite build` or `suite add`)")
    try:
        if plan:
            dctx, plans = plan_mirrors(cfg, root, list(mirror_ids) or None)
            for line in plan_lines(dctx, plans, cfg.validation):
                click.echo(line)
            return
        result = validate_suite(cfg, root, list(mirror_ids) or None, progress=lambda m: click.echo(m, err=True))
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo("")
    for r in result.mirrors.values():
        for line in r.lines():
            click.echo(line)
    passed = sum(r.verdict == "pass" for r in result.mirrors.values())
    click.echo(f"{passed}/{len(result.mirrors)} Mirrors passed on the server; reports in {root / 'mirrors'}")
    if not result.ok:
        raise click.exceptions.Exit(1)


@suite.command("verify")
@click.argument("root", required=False, type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--require-validation", is_flag=True, help="Also fail when a Mirror has no passing on-server validation.")
@click.pass_context
@_friendly_errors
def suite_verify(ctx: click.Context, root: Path | None, require_validation: bool) -> None:
    """Check a suite against its lockfile and re-run static analysis on every compiled pack."""
    from mirrorcraft.core.hashing import sha256_file
    from mirrorcraft.core.lockfile import Lockfile
    from mirrorcraft.core.packing import read_zip
    from mirrorcraft.design.context import DesignContext
    from mirrorcraft.design.suite import validation_state
    from mirrorcraft.rules.analyze import analyze
    from mirrorcraft.rules.manifest import RuleManifest
    from mirrorcraft.rules.view import DataView, PackFiles

    cfg = _config(ctx)
    root = root or Path(cfg.suite.output_dir) / cfg.suite.id
    if not (root / "suite.lock.json").is_file():
        raise click.ClickException(f"no suite at {root} (create it with `suite build` or `suite add`)")
    problems = Lockfile.load(root / "suite.lock.json").verify(root)
    dctx = DesignContext(cfg)
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    for row in index:
        mdir = root / "mirrors" / row["id"]
        manifest = RuleManifest.load(mdir / "manifest.json")
        tasks = dctx.task_specs(manifest.selected_tasks)
        stored = dict(read_zip(mdir / "pack.zip"))
        recompiled = dctx.evaluate(manifest)
        if recompiled.compiled is None or recompiled.compiled.files != stored:
            problems.append(f"{row['id']}: pack.zip does not match a fresh compile of manifest.json")
        groups = recompiled.compiled.rule_groups() if recompiled.compiled else manifest.rule_groups()
        mirror = DataView(dctx.vanilla, PackFiles(stored))
        report = analyze(dctx.view, mirror, cfg.rules.world, tasks, dctx.policy, vanilla_graph=dctx.graph, rules=groups)
        if not report.ok:
            problems += [f"{row['id']}: {h}" for h in report.hard_failures]
        server = validation_state(mdir, sha256_file(mdir / "pack.zip"))
        if server == "fail":
            problems.append(f"{row['id']}: failed on-server validation (see mirrors/{row['id']}/validation.json)")
        elif require_validation and server != "pass":
            problems.append(f"{row['id']}: " + ("validation.json is for a different pack" if server == "stale" else "not validated on a server"))
        click.echo(f"{row['id']}: static {report.verdict} ({len(report.changes)} changed actions), "
                   f"server {server or 'not validated'}")
    for p in problems:
        click.echo(f"PROBLEM {p}")
    click.echo(f"{len(index)} mirrors, {len(problems)} problems")
    if problems:
        raise click.exceptions.Exit(1)


# --------------------------------------------------------------------------- design (manual / agent-driven)


@main.group()
def design() -> None:
    """Run the Designer/Judge by hand or from a coding agent: print prompts, check responses."""


def _suite_rows(cfg: MirrorCraftConfig) -> list[dict[str, Any]]:
    from mirrorcraft.rules.analyze import StaticReport

    root = Path(cfg.suite.output_dir) / cfg.suite.id / "mirrors"
    rows = []
    for mdir in sorted(root.glob("*/report.json")) if root.is_dir() else []:
        report = StaticReport.model_validate_json(mdir.read_text(encoding="utf-8"))
        rows.append({"id": mdir.parent.name, "changed_actions": sorted(c.key for c in report.changes),
                     "descriptions": [c.description for c in report.changes]})
    return rows


@design.command("prompt")
@click.argument("role", type=click.Choice(["designer", "judge"]))
@click.option("--mirror", "mirror_id", default="draft", help="Mirror id to design.")
@click.option("--spec", "spec_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None,
              help="Current spec / Designer response (designer: revise it; judge: the candidate).")
@click.option("--judge-report", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None,
              help="Preceding Judge report (designer role).")
@click.option("--theme", default="", help="This Mirror's design theme (added to suite.constraints).")
@click.option("--system/--no-system", default=True, help="Include the system prompt.")
@click.pass_context
@_friendly_errors
def design_prompt(ctx: click.Context, role: str, mirror_id: str, spec_path: Path | None, judge_report: Path | None,
                  theme: str, system: bool) -> None:
    """Print the full Designer or Judge prompt (paste it into any chat model)."""
    from mirrorcraft.design.context import DesignContext
    from mirrorcraft.design.llm import PromptBuilder
    from mirrorcraft.rules.manifest import RuleManifest

    cfg = _config(ctx)
    dctx = DesignContext(cfg)
    pb = PromptBuilder(dctx)
    existing = _suite_rows(cfg)
    raw = json.loads(spec_path.read_text(encoding="utf-8")) if spec_path else None
    if role == "designer":
        static = None
        spec = None
        if raw is not None:
            manifest = RuleManifest.from_data({**raw, "id": mirror_id} if "changes" in raw else raw)
            spec = json.loads(manifest.model_dump_json(include={"selected_tasks", "changes"}))
            static = dctx.evaluate(manifest).feedback()
        jr = json.loads(judge_report.read_text(encoding="utf-8")) if judge_report else None
        text = pb.designer_user(mirror_id, spec=spec, static_report=static, judge_report=jr, existing=existing, theme=theme)
        sys_text = pb.designer_system()
    else:
        if raw is None:
            raise click.ClickException("the judge prompt needs --spec (the candidate)")
        manifest = RuleManifest.from_data(raw)
        ev = dctx.evaluate(manifest)
        if not ev.ok:
            raise click.ClickException("the candidate fails static analysis; fix it before judging:\n" + "\n".join(ev.feedback()["hard_failures"]))
        text = pb.judge_user(ev, raw, theme)
        sys_text = pb.judge_system()
    if system:
        click.echo(f"=== SYSTEM ===\n{sys_text}\n=== USER ===")
    click.echo(text)


@design.command("accept")
@click.argument("spec_path", metavar="SPEC", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--mirror", "mirror_id", required=True, help="Mirror id to store it under in the current suite.")
@click.option("--judge-report", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None,
              help="The Judge's report (its verdict must be accept with no hard failures).")
@click.option("--designer-name", default="manual", help="Recorded as provenance.designer.")
@click.pass_context
@_friendly_errors
def design_accept(ctx: click.Context, spec_path: Path, mirror_id: str, judge_report: Path | None, designer_name: str) -> None:
    """Check a Designer response and store it as a Mirror of the current suite."""
    from mirrorcraft.design.context import DesignContext
    from mirrorcraft.design.suite import write_mirror
    from mirrorcraft.rules.manifest import RuleManifest

    cfg = _config(ctx)
    raw = json.loads(spec_path.read_text(encoding="utf-8"))
    manifest = RuleManifest.from_data(raw).model_copy(update={"id": mirror_id})
    manifest = RuleManifest.from_data(json.loads(manifest.model_dump_json()))
    manifest.provenance.setdefault("designer", designer_name)
    if judge_report:
        jr = json.loads(judge_report.read_text(encoding="utf-8"))
        from mirrorcraft.design.llm import judge_accepts

        ok, why = judge_accepts(jr, manifest.selected_tasks)
        if not ok:
            raise click.ClickException(f"the Judge did not accept this spec: {why}")
        manifest.provenance["judge"] = {"verdict": "accept", "confidence": jr.get("confidence"), "summary": jr.get("summary", "")}
    ev = DesignContext(cfg).evaluate(manifest)
    if not ev.ok:
        detail = ev.compile_errors or (ev.report.hard_failures if ev.report else [])
        raise click.ClickException("not accepted:\n  - " + "\n  - ".join(detail))
    if any(set(r["changed_actions"]) == set(ev.signature()) for r in _suite_rows(cfg) if r["id"] != mirror_id):
        raise click.ClickException("another Mirror in this suite already changes exactly these actions")
    out = Path(cfg.suite.output_dir) / cfg.suite.id / "mirrors" / mirror_id
    row = write_mirror(out, ev)
    click.echo(f"stored {mirror_id} in {out} ({len(ev.report.changes) if ev.report else 0} changed actions, pack {row['pack_sha256'][:16]}...)")
    from mirrorcraft.design.suite import finalize_suite

    finalize_suite(Path(cfg.suite.output_dir) / cfg.suite.id)
    click.echo("index and lockfile refreshed")


if __name__ == "__main__":
    main()
