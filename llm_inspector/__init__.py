"""
llm_inspector — storage, async queue pipeline, and SDK patches.

Quickstart (patches every supported SDK and starts the background worker):

    import llm_inspector
    llm_inspector.auto()

Providers patched (silently skipped if the SDK is not installed):
  - OpenAI   (openai.resources.chat.completions.Completions.create)
  - Anthropic (anthropic.resources.messages.Messages.create)
  - Gemini   (google.genai.models.Models.generate_content)

Or use individual symbols:

    from llm_inspector import start_worker, enqueue_event
    from llm_inspector.patches import patch_openai, patch_anthropic, patch_gemini
"""

from llm_inspector.queue_worker import enqueue_event, flush_worker, get_stats, start_worker
from llm_inspector.patches import (
    apply_all_patches,
    patch_anthropic,
    patch_gemini,
    patch_openai,
)
from llm_inspector.storage import db_path
from llm_inspector.spans import ContextThreadPoolExecutor, copy_context, span
from llm_inspector.config import configure
from llm_inspector.patches.bedrock_patch import wrap_bedrock
from llm_inspector.prompts import (
    register_prompt,
    get_prompt,
    list_prompts,
    get_prompt_versions,
)
from llm_inspector.datasets import (
    create_dataset,
    add_to_dataset,
    list_datasets,
    get_dataset,
)
from llm_inspector.evals import run_eval, run_regression, compare_eval_runs
from llm_inspector.annotations import annotate
from llm_inspector.budgets import set_budget, get_budgets


def auto() -> None:
    """
    Convenience entry-point: start the background worker and install all
    registered SDK patches in one call.

    Idempotent — safe to call multiple times; subsequent calls are no-ops.
    SDKs that are not installed are silently skipped.
    """
    start_worker()
    apply_all_patches()


def flush(timeout: float = 3.0) -> None:
    """Flush queued trace events synchronously before continuing or exiting."""
    flush_worker(timeout=timeout)


def stats() -> dict[str, int]:
    """Return trace pipeline counters: ``queued``, ``dropped``, and ``written``."""
    return get_stats()


__all__ = [
    "auto",
    "flush",
    "stats",
    "enqueue_event",
    "start_worker",
    "apply_all_patches",
    "patch_openai",
    "patch_anthropic",
    "patch_gemini",
    "db_path",
    "span",
    "copy_context",
    "ContextThreadPoolExecutor",
    "configure",
    "wrap_bedrock",
    "register_prompt",
    "get_prompt",
    "list_prompts",
    "get_prompt_versions",
    "create_dataset",
    "add_to_dataset",
    "list_datasets",
    "get_dataset",
    "run_eval",
    "run_regression",
    "compare_eval_runs",
    "annotate",
    "set_budget",
    "get_budgets",
]
__version__ = "0.5.0"
