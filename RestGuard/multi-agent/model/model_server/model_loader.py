import logging

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
from peft import PeftModel
from config import CONFIG


def load_model():
    logging.info("Loading base model ...")
    tokenizer = AutoTokenizer.from_pretrained(
        CONFIG["base_model_path"],
        trust_remote_code=True
    )

    base_model = AutoModelForCausalLM.from_pretrained(
        CONFIG["base_model_path"],
        torch_dtype=torch.bfloat16,
        device_map="auto",
        trust_remote_code=True
    )

    logging.info("Loading LoRA adapters ...")
    model = PeftModel.from_pretrained(
        base_model,
        CONFIG["adapters"]["detect"],
        adapter_name="detect"
    )
    model.load_adapter(CONFIG["adapters"]["refactor"], adapter_name="refactor")

    model.eval()
    logging.info("All adapters loaded successfully!")
    return model, tokenizer