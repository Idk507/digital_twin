import json
from openai import OpenAI
import config

client = OpenAI(base_url='https://api.tokenfactory.eu-south1.nebius.com/v1/', api_key=config.NEBIUS_API_KEY)
print("Using model:", config.NEBIUS_MODEL)

# Test 1: connection and model list
models = [m.id for m in client.models.list().data]
print(f"\n[1] Connected. {len(models)} models available.")
print("    Your model is listed:", config.NEBIUS_MODEL in models)

# Test 2: plain chat
resp = client.chat.completions.create(
    model=config.NEBIUS_MODEL,
    messages=[{"role": "user", "content": "In one sentence, what is PM2.5?"}],
    max_tokens=400,
)
print("\n[2] Chat reply:", resp.choices[0].message.content)

# Test 3: tool calling
tools = [{
    "type": "function",
    "function": {
        "name": "get_aqi",
        "description": "Get live air quality for an Indian city",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    },
}]
resp = client.chat.completions.create(
    model=config.NEBIUS_MODEL,
    messages=[{"role": "user", "content": "How is the air in Delhi right now?"}],
    tools=tools,
    tool_choice="auto",
    max_tokens=400,
)
calls = resp.choices[0].message.tool_calls
if calls:
    args = json.loads(calls[0].function.arguments)
    print("\n[3] Tool call OK:", calls[0].function.name, args)
else:
    print("\n[3] No tool call. The model answered directly instead.")