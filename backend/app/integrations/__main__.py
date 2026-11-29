"""Run local dependency checks or an explicitly requested Gemini smoke test."""

import argparse
from dataclasses import asdict
import json

from ..contracts.ports import ModelLimits
from .gemini import GeminiAdapter, probe_gemini
from .parsers import probe_parsers
from .rtk import probe_rtk

SMOKE_PROMPT = "Reply with the single word ready."
SMOKE_LIMITS = ModelLimits(max_input_bytes=128, max_output_tokens=128, max_requests=1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Allow one Gemini request using a fixed synthetic prompt.")
    args = parser.parse_args()
    parsers = probe_parsers()
    gemini = probe_gemini()
    report = {"dependencies": [asdict(probe) for probe in (*parsers, probe_rtk(), gemini)]}
    exit_code = 0 if all(probe.state == "available" for probe in parsers) else 1
    if args.live:
        adapter = GeminiAdapter.from_environment(SMOKE_LIMITS) if gemini.state == "configured" else None
        if adapter is None:
            report["gemini_smoke"] = {"state": "unavailable", "requests_used": 0}
            exit_code = 1
        else:
            result = adapter.generate(SMOKE_PROMPT, category="smoke")
            state = result.state
            if state == "completed" and (result.text or "").strip().casefold() != "ready":
                state = "unexpected_response"
            report["gemini_smoke"] = {
                "state": state,
                "requests_used": adapter.requests_used,
                "provider_status": result.provider_status,
                "finish_reason": result.finish_reason,
                "model_version": result.model_version,
                "usage": result.usage.model_dump(mode="json") if result.usage else None,
                "thought_tokens": result.thought_tokens,
                "total_tokens": result.total_tokens,
            }
            if state != "completed":
                exit_code = 1
    print(json.dumps(report, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
