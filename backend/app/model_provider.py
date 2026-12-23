"""写稿、审核、周报和主题建议共用的模型调用入口。"""

from .codex_provider import GenerationFailure, run_codex
from .config import settings
from .deepseek_provider import run_deepseek, run_internal


def run_model(run_dir, provider, model, effort, *, timeout=None, max_tokens=None, full_read_budget=False):
    """按任务冻结的模型服务执行一次调用，返回 JSON 结果和用量。"""
    timeout = timeout or settings.provider_timeout(provider)
    if provider in ("deepseek", "internal"):
        call = run_deepseek if provider == "deepseek" else run_internal
        max_tokens = max_tokens or settings.deepseek_max_tokens
        if provider == "internal":
            # 内网模型的思考也计入输出，上限过小时写不到正文就会中断。
            max_tokens = max(max_tokens, settings.paper_output_tokens)
        options = {"full_read_budget": True} if full_read_budget else {}
        return call(
            run_dir,
            model,
            effort,
            timeout,
            settings.deepseek_api_key_file if provider == "deepseek" else None,
            max_tokens,
            **options,
        )
    if provider == "codex":
        (run_dir / "workspace").mkdir(exist_ok=True)
        return run_codex(settings.codex_binary, run_dir, model, effort, timeout)
    raise GenerationFailure("unknown_provider", "任务的模型服务未配置，未调用模型")
