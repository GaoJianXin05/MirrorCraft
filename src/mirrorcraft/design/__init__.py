"""Designing Mirror rule sets: designers (random sampler, LLM Designer/Judge) and suites."""

from mirrorcraft.design import llm as _llm  # noqa: F401  (registers the llm designer)
from mirrorcraft.design import sampler as _sampler  # noqa: F401  (registers the sampler designer)
