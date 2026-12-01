import re
import sys
import time

from openai import APIConnectionError, APITimeoutError, OpenAI, RateLimitError

import config
import tools

client = OpenAI(base_url=config.NEBIUS_BASE_URL, api_key=config.NEBIUS_API_KEY)

RETRYABLE = (APIConnectionError, APITimeoutError, RateLimitError)


def _chat(**kwargs):
    """Call Nebius, retrying a couple of times on temporary network/rate-limit errors."""
    for attempt in range(3):
        try:
            return client.chat.completions.create(**kwargs)
        except RETRYABLE:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def _clean(text):
    """Remove any <think>...</think> reasoning the model may include in its answer."""
    return re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL).strip()


def run_agent(system_prompt, user_message, tool_specs=None, tool_runner=None,
              max_steps=6, temperature=0.2, max_tokens=1500, verbose=False):
    """Ask the model a question. Whenever it requests a tool, run it and feed the
    result back, until it gives a final answer or we run out of steps.

    tool_specs=None  -> use all tools from tools.py
    tool_specs=[]    -> no tools at all (plain question and answer)"""
    tool_specs = tools.TOOL_SPECS if tool_specs is None else tool_specs
    tool_runner = tool_runner or tools.call_tool

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ]
    trace = []
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    started = time.time()

    def finish(answer, steps, finished):
        return {"answer": answer, "steps": steps, "finished": finished,
                "tool_calls": trace, "usage": usage,
                "seconds": round(time.time() - started, 2)}

    for step in range(1, max_steps + 1):
        kwargs = dict(model=config.NEBIUS_MODEL, messages=messages,
                      temperature=temperature, max_tokens=max_tokens)
        if tool_specs:
            kwargs.update(tools=tool_specs, tool_choice="auto")
        resp = _chat(**kwargs)

        if resp.usage:
            usage["prompt_tokens"] += resp.usage.prompt_tokens or 0
            usage["completion_tokens"] += resp.usage.completion_tokens or 0

        msg = resp.choices[0].message
        calls = msg.tool_calls or []
        if not calls:
            return finish(_clean(msg.content), step, True)

        # Record the model's request, then answer each tool call
        messages.append({
            "role": "assistant",
            "content": msg.content or "",
            "tool_calls": [{"id": c.id, "type": "function",
                            "function": {"name": c.function.name,
                                         "arguments": c.function.arguments}} for c in calls],
        })
        for c in calls:
            result = tool_runner(c.function.name, c.function.arguments)
            trace.append({"tool": c.function.name, "arguments": c.function.arguments,
                          "result": result})
            if verbose:
                print(f"  [tool] {c.function.name}({c.function.arguments})")
            messages.append({"role": "tool", "tool_call_id": c.id, "content": result})

    return finish(f"I could not finish within {max_steps} steps.", max_steps, False)


if __name__ == "__main__":
    # Never crash on characters the Windows console cannot display
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    SYSTEM = (
        "You are an air quality analyst for Indian cities. "
        "Use the tools to get facts. Never invent numbers; every number you state must "
        "come from a tool result. If a tool returns an error, read it and try again. "
        "Answer concisely."
    )
    question = " ".join(sys.argv[1:]) or \
        "Which city has the worst air right now, and what is driving it?"

    print("Question:", question, "\n")
    result = run_agent(SYSTEM, question, verbose=True)
    print("\nAnswer:", result["answer"])
    print(f"\nsteps={result['steps']}  tool_calls={len(result['tool_calls'])}  "
          f"tokens={result['usage']['prompt_tokens']}+{result['usage']['completion_tokens']}  "
          f"time={result['seconds']}s")