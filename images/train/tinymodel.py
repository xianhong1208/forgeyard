"""A tiny random chat model for the trainer's tests (1.8.1, #41): a real Qwen2 class with real files (config.json,
safetensors, a word-level tokenizer with a chat template), a few hundred kilobytes, made offline with a fixed seed.
It learns nothing useful; it makes forgeyard_train.py load, train, checkpoint, resume and write an adapter the way it
does with a real model.

    python tinymodel.py <directory>

Needs torch, transformers and tokenizers (the trainer image's own environment).
"""

from __future__ import annotations

import sys
from pathlib import Path

WORDS = ["hello", "world", "what", "is", "the", "answer", "forty", "two", "yes", "no", "a", "cat", "dog", "?", ".",
         "user", "assistant", "system", "you", "are", "helpful"]
SPECIAL = ["<pad>", "<unk>", "<|im_start|>", "<|im_end|>"]
TEMPLATE = ("{% for m in messages %}<|im_start|>{{ m['role'] }} {{ m['content'] }} <|im_end|> {% endfor %}"
            "{% if add_generation_prompt %}<|im_start|>assistant {% endif %}")


def make(out: Path) -> Path:
    import torch
    from tokenizers import Tokenizer, models, pre_tokenizers
    from transformers import PreTrainedTokenizerFast, Qwen2Config, Qwen2ForCausalLM

    torch.manual_seed(0)
    out.mkdir(parents=True, exist_ok=True)
    vocab = {t: i for i, t in enumerate(SPECIAL + WORDS)}
    tok = Tokenizer(models.WordLevel(vocab, unk_token="<unk>"))
    tok.pre_tokenizer = pre_tokenizers.Sequence([pre_tokenizers.Whitespace(), pre_tokenizers.Punctuation()])
    fast = PreTrainedTokenizerFast(tokenizer_object=tok, pad_token="<pad>", unk_token="<unk>", eos_token="<|im_end|>",
                                   bos_token=None, model_max_length=128)
    fast.add_special_tokens({"additional_special_tokens": ["<|im_start|>"]})
    fast.chat_template = TEMPLATE
    fast.save_pretrained(out)
    cfg = Qwen2Config(vocab_size=len(vocab), hidden_size=32, intermediate_size=64, num_hidden_layers=2,
                      num_attention_heads=2, num_key_value_heads=1, max_position_embeddings=128,
                      pad_token_id=0, eos_token_id=3, tie_word_embeddings=False)
    Qwen2ForCausalLM(cfg).save_pretrained(out, safe_serialization=True)
    return out


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print(make(Path(sys.argv[1])))
