'use strict';
// Skill registry. Signatures live in spec.json (shared with the Python side); this file binds
// them to implementations and validates arguments against them.

const { SPEC, SkillError } = require('./util');
const { mine, attack } = require('./gather');
const { craftGrid, smelt, enchant } = require('./crafting');
const { explore, prepareAccess, ascend, collect } = require('./movement');
const { place, equip, trade, wait } = require('./misc');

const IMPLEMENTATIONS = {
  mine,
  explore,
  prepare_access: prepareAccess,
  craft_grid: craftGrid,
  smelt,
  attack,
  enchant,
  place,
  equip,
  collect,
  ascend,
  trade,
  wait,
};

const ID = /^[a-z0-9_]+$/;

function checkGrid(value) {
  if (!Array.isArray(value) || !value.length || value.length > 3) return 'must be 1-3 rows';
  for (const row of value) {
    if (!Array.isArray(row) || !row.length || row.length > 3) return 'each row must have 1-3 cells';
    for (const cell of row) {
      if (cell !== null && (typeof cell !== 'string' || (cell !== '' && !ID.test(cell)))) {
        return 'cells must be item ids or null';
      }
    }
  }
  return null;
}

function stripNamespace(value) {
  return typeof value === 'string' && value.startsWith('minecraft:') ? value.slice(10) : value;
}

// Returns normalized args or throws SkillError('invalid_args').
function parseArgs(skill, raw) {
  const args = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {};
  const out = {};
  const unknown = Object.keys(args).filter((k) => !(k in skill.args));
  if (unknown.length) throw new SkillError('invalid_args', `${skill.name} has no argument ${unknown.join(', ')}`);
  for (const [name, a] of Object.entries(skill.args)) {
    let v = args[name];
    if (v === undefined || v === null) {
      if (a.required) throw new SkillError('invalid_args', `${skill.name} needs '${name}'`);
      if (a.default !== undefined) out[name] = a.default;
      continue;
    }
    switch (a.type) {
      case 'string':
        v = stripNamespace(v);
        if (typeof v !== 'string' || !ID.test(v)) throw new SkillError('invalid_args', `'${name}' must be an id like oak_log`);
        break;
      case 'int':
        if (typeof v === 'string' && /^-?\d+$/.test(v.trim())) v = Number(v);
        if (!Number.isInteger(v)) throw new SkillError('invalid_args', `'${name}' must be an integer`);
        if ((a.min !== undefined && v < a.min) || (a.max !== undefined && v > a.max)) {
          throw new SkillError('invalid_args', `'${name}' must be between ${a.min} and ${a.max}`);
        }
        break;
      case 'enum':
        if (!a.values.includes(v)) throw new SkillError('invalid_args', `'${name}' must be one of ${a.values.join(', ')}`);
        break;
      case 'grid': {
        if (Array.isArray(v)) v = v.map((row) => (Array.isArray(row) ? row.map((c) => (c === null ? null : stripNamespace(c))) : row));
        const problem = checkGrid(v);
        if (problem) throw new SkillError('invalid_args', `'${name}' ${problem}`);
        break;
      }
      default:
        throw new Error(`spec.json: unknown arg type ${a.type}`);
    }
    out[name] = v;
  }
  return out;
}

const SKILLS = Object.fromEntries(SPEC.skills.map((s) => {
  const run = IMPLEMENTATIONS[s.name];
  if (!run) throw new Error(`spec.json skill ${s.name} has no implementation`);
  return [s.name, { ...s, run }];
}));

for (const name of Object.keys(IMPLEMENTATIONS)) {
  if (!SKILLS[name]) throw new Error(`skill ${name} is implemented but missing from spec.json`);
}

module.exports = { SKILLS, SPEC, parseArgs };
