import asyncio
import sys

from compliance_planner.config import load_models
from compliance_planner.llm import build_client


async def run(prompt: str) -> None:
    config = next(iter(load_models().values()))
    client = build_client(config)
    response = await client.complete("You are a concise assistant.", prompt, max_tokens=200)
    print(response.text)
    print(
        f"[{response.model_id}] in={response.input_tokens} out={response.output_tokens} "
        f"cost=${response.cost_usd:.6f} latency={response.latency_ms:.0f}ms"
    )


if __name__ == "__main__":
    asyncio.run(run(" ".join(sys.argv[1:]) or "Reply with the word OK."))