"""Set paths to your local base model and fine-tuned adapters before starting app.py."""

CONFIG = {
    "base_model_path": "/path/to/base-model",
    "adapters": {
        "detect": "/path/to/Q-D-SFT-adapter",
        "refactor": "/path/to/Q-R-SFT-adapter",
    },
    "model_name": "Qwen2.5-Coder-14B-Instruct",
    "template": "qwen",
    "host": "0.0.0.0",
    "port": 6006,
    "max_new_tokens": 6144,
    "temperature": 0.1,
    "top_p": 0.9,
}
