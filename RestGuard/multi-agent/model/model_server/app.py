import threading
import torch
from flask import Flask, request, jsonify
from model_loader import load_model
from config import CONFIG

app = Flask(__name__)
model, tokenizer = load_model()
lock = threading.Lock()


# def build_prompt(messages: list) -> str:
#     system = next((m["content"] for m in messages if m["role"] == "system"), "")
#     history = [m for m in messages if m["role"] in ("user", "assistant")]
#
#     prompt = ""
#     for i, msg in enumerate(history):
#         if msg["role"] == "user":
#             if i == 0 and system:
#                 prompt += f"[INST] <<SYS>>\n{system}\n<</SYS>>\n\n{msg['content']} [/INST]"
#             else:
#                 prompt += f"[INST] {msg['content']} [/INST]"
#         elif msg["role"] == "assistant":
#             prompt += f" {msg['content']} </s><s>"
#     return prompt
def build_prompt(messages: list) -> str:
    return tokenizer.apply_chat_template(
        messages,
        tokenize=False,
        add_generation_prompt=True
    )

def generate(messages: list, scene: str, params: dict) -> str:
    model.set_adapter(scene)  # 切换 adapter

    prompt = build_prompt(messages)
    inputs = tokenizer(prompt, return_tensors="pt").to(model.device)

    with torch.no_grad():
        outputs = model.generate(
            **inputs,
            max_new_tokens=params.get("max_new_tokens", CONFIG["max_new_tokens"]),
            temperature=params.get("temperature", CONFIG["temperature"]),
            top_p=params.get("top_p", CONFIG["top_p"]),
            do_sample=True,
            pad_token_id=tokenizer.eos_token_id,
            eos_token_id=tokenizer.eos_token_id,
        )

    new_tokens = outputs[0][inputs["input_ids"].shape[1]:]
    return tokenizer.decode(new_tokens, skip_special_tokens=True)


def handle_request(scene: str):
    data = request.get_json()
    if not data or "messages" not in data:
        return {"error": "messages field is required"}, 400

    params = {
        "max_new_tokens": data.get("max_new_tokens", CONFIG["max_new_tokens"]),
        "temperature": data.get("temperature", CONFIG["temperature"]),
        "top_p": data.get("top_p", CONFIG["top_p"]),
    }

    with lock:
        try:
            response_text = generate(data["messages"], scene, params)
        except torch.cuda.OutOfMemoryError:
            torch.cuda.empty_cache()
            return {"error": "OOM, try reducing max_new_tokens"}, 500
        except Exception as e:
            return {"error": str(e)}, 500

    return {
        "model": CONFIG["model_name"],
        "scene": scene,
        "response": response_text,
        "status": "ok"
    }, 200


@app.route("/v1/chat/detect", methods=["POST"])
def chat_scene1():
    return handle_request("detect")


@app.route("/v1/chat/refactor", methods=["POST"])
def chat_scene2():
    return handle_request("refactor")


@app.route("/health", methods=["GET"])
def health():
    return {
        "status": "healthy",
        "model": CONFIG["model_name"],
        "available_scenes": list(CONFIG["adapters"].keys()),
        "device": str(next(model.parameters()).device)
    }


if __name__ == "__main__":
    app.run(
        host=CONFIG["host"],
        port=CONFIG["port"],
        debug=False,
        threaded=True
    )