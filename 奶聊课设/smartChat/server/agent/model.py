from pathlib import Path


class LocalQwen:
    """单个后台推理任务独占此实例；首次使用时从本地快照加载。"""

    def __init__(self, directory: Path):
        self.directory = directory
        self.model = None
        self.processor = None

    def load(self):
        path = self.directory
        ref = path / "refs" / "main"
        if ref.is_file():
            path = path / "snapshots" / ref.read_text().strip()
        if not (path / "config.json").is_file():
            raise FileNotFoundError(f"找不到本地 Qwen 模型快照：{path}")
        from transformers import AutoProcessor, Qwen3VLForConditionalGeneration

        self.processor = AutoProcessor.from_pretrained(path, local_files_only=True)
        self.model = Qwen3VLForConditionalGeneration.from_pretrained(
            path, dtype="auto", device_map="auto", local_files_only=True
        ).eval()

    def generate(self, instruction: str, prompt: str, max_new_tokens: int = 192) -> str:
        if self.model is None:
            self.load()
        import torch

        turns = [{"role": "system", "content": [{"type": "text", "text": instruction}]},
                 {"role": "user", "content": [{"type": "text", "text": prompt}]}]
        inputs = self.processor.apply_chat_template(
            turns, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt"
        ).to(self.model.device)
        with torch.inference_mode():
            output = self.model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        answer = self.processor.decode(output[0, inputs.input_ids.shape[1]:], skip_special_tokens=True).strip()
        if not answer:
            raise ValueError("模型返回了空文本")
        return answer
