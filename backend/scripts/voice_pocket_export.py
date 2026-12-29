"""Pocket-TTS 한국어(100M)를 PyTorch 없이 돌릴 수 있는 ONNX 묶음으로 바꾼다.

서버에서 돌리지 않는다. 개발 PC의 컨테이너에서 한 번 만들고, 나온 폴더만 서버로 옮긴다.

    pip install "torch==2.9.1" pocket-tts==4.0.1 onnx onnxruntime onnxscript soundfile
    python scripts/voice_pocket_export.py --voices docs/voice/reference --out <폴더>

- 가중치: ummjevel/pocket-tts-korean-100m-distilled (CC BY 4.0, 커밋 고정)
- 목소리: 글로만 설명해 만든 합성 음성. 실존 인물 음성을 넣지 않는다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

import numpy as np
import torch
from onnxruntime.quantization import QuantType, quantize_dynamic
from pocket_tts import TTSModel
from pocket_tts.modules.attention import StreamingMultiheadAttention
from pocket_tts.modules.conv import StreamingConv1d, StreamingConvTranspose1d
from pocket_tts.modules.rope import apply_rope
from torch import nn
from torch.nn import functional as F

REPO = "ummjevel/pocket-tts-korean-100m-distilled"
REVISION = "c0999284552ff292655f3d8a40cfab780e1ec379"

# 모델 코드는 상태를 제자리에서 고친다. ONNX는 그럴 수 없어 상태를 입력·출력으로 꺼낸다
BUS: dict = {}


def attention(self, query, model_state, attn_mask=None):
    b, t, _ = query.shape
    p, d, h = self.in_proj(query), self.dim_per_head, self.num_heads
    q, k, v = (x.reshape(b, t, h, d) for x in p.chunk(3, dim=-1))
    q, k = apply_rope(q, k, BUS["offset"], self.rope.max_period)
    new = torch.stack([k, v])
    BUS["new"].append(new)
    both = torch.cat([BUS["past"][len(BUS["new"]) - 1], new], dim=2)
    x = F.scaled_dot_product_attention(
        q.transpose(1, 2), both[0].transpose(1, 2), both[1].transpose(1, 2), BUS["mask"]
    )
    return self.out_proj(x.transpose(1, 2).reshape(b, t, h * d))


def conv(self, x, model_state):
    keep = self._effective_kernel_size - self._stride
    if keep:
        x = torch.cat([BUS["conv"][len(BUS["conv_new"])], x], dim=-1)
        BUS["conv_new"].append(x[..., -keep:])
    return self.conv(x)


def conv_transpose(self, x, mimi_state):
    keep = self._kernel_size - self._stride
    y = self.convtr(x)
    if not keep:
        return y
    head = y[..., :keep] + BUS["conv"][len(BUS["conv_new"])]
    y = torch.cat([head, y[..., keep:]], dim=-1)
    tail = y[..., -keep:]
    if self.convtr.bias is not None:
        tail = tail - self.convtr.bias[:, None]
    BUS["conv_new"].append(tail)
    return y[..., :-keep]


def causal(t: torch.Tensor, past: torch.Tensor, context: int | None) -> torch.Tensor:
    q = past.shape[3] + torch.arange(t.shape[1])
    k = torch.arange(past.shape[3] + t.shape[1])
    delta = q[:, None] - k[None, :]
    mask = delta >= 0
    return mask & (delta < context) if context else mask


class Speaker(nn.Module):
    """글(또는 바로 앞 소리)을 받아 다음 소리 조각과 끝났는지를 낸다."""

    def __init__(self, lm):
        super().__init__()
        self.lm = lm

    def forward(self, tokens, latent, noise, past):
        x = torch.cat([self.lm.conditioner(tokens), self.lm.input_linear(latent)], dim=1)
        BUS.update(past=past, new=[], offset=past.shape[3], mask=causal(x, past, None))
        last = self.lm.out_norm(self.lm.transformer(x, {}))[:, -1]
        zero, one = torch.zeros_like(noise[:, :1]), torch.ones_like(noise[:, :1])
        out = noise + self.lm.flow_net(last, zero, one, noise)
        return out[:, None], self.lm.out_eos(last), torch.stack(BUS["new"])


class Decoder(nn.Module):
    """소리 조각을 24kHz 파형으로 푼다."""

    def __init__(self, lm, mimi, context):
        super().__init__()
        self.lm, self.mimi, self.context = lm, mimi, context

    def forward(self, latent, offset, past, *conv_state):
        x = (latent * self.lm.emb_std + self.lm.emb_mean).transpose(1, 2)
        BUS.update(conv=conv_state, conv_new=[], past=past, new=[], offset=offset)
        emb = self.mimi.upsample(self.mimi.quantizer(x), {})
        BUS["mask"] = causal(emb.transpose(1, 2), past, self.context)
        (emb,) = self.mimi.decoder_transformer(emb, {})
        wav = self.mimi.decoder(emb, {})
        return wav, torch.stack(BUS["new"]), *BUS["conv_new"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--voices", type=Path, required=True, help="nova.wav coral.wav … 폴더")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    out = args.out
    (out / "voices").mkdir(parents=True, exist_ok=True)

    m = TTSModel.load_model(config=f"hf://{REPO}/config.yaml@{REVISION}").eval()
    lm, mimi = m.flow_lm, m.mimi
    assert lm.flow_type == "lsd" and lm.z_proj is None

    # 목소리 준비 상태는 원래 코드로 만든다(아래에서 함수를 바꾸기 전)
    for ref in sorted([*args.voices.glob("*.flac"), *args.voices.glob("*.wav")]):
        state = m.get_state_for_audio_prompt(ref)
        kv = torch.stack([s["cache"][:, :, : int(s["offset"][0])] for s in state.values()])
        np.save(out / "voices" / f"{ref.stem}.npy", kv.numpy().astype(np.float16))
        print("voice", ref.stem, tuple(kv.shape), flush=True)

    StreamingMultiheadAttention.forward = attention
    StreamingConv1d.forward = conv
    StreamingConvTranspose1d.forward = conv_transpose

    layers, heads = len(lm.transformer.layers), lm.transformer.layers[0].self_attn.num_heads
    size = lm.transformer.layers[0].self_attn.dim_per_head
    past = torch.zeros(layers, 2, 1, 7, heads, size)
    with torch.no_grad():
        torch.onnx.export(
            Speaker(lm),
            (torch.ones(1, 5, dtype=torch.long), torch.zeros(1, 1, lm.ldim),
             torch.zeros(1, lm.ldim), past),
            str(out / "speaker_f32.onnx"),
            input_names=["tokens", "latent", "noise", "past"],
            output_names=["next", "eos", "new"],
            dynamic_axes={"tokens": {1: "t"}, "latent": {1: "l"}, "past": {3: "p"},
                          "new": {3: "n"}},
            opset_version=17, dynamo=False,
        )  # fmt: skip
        dt = mimi.decoder_transformer.transformer
        attn = dt.layers[0].self_attn
        dpast = torch.zeros(len(dt.layers), 2, 1, 3, attn.num_heads, attn.dim_per_head)
        # 합성곱 상태는 실제로 지나가는 순서대로 모양을 알아낸다
        shapes: list[tuple] = []

        class Probe:
            def __getitem__(self, i):
                shapes.append(self.next)
                return torch.zeros(self.next)

        probe = Probe()
        seen_conv, seen_tr = conv, conv_transpose

        def probe_conv(self, x, s):
            probe.next = (1, self.conv.in_channels, self._effective_kernel_size - self._stride)
            return seen_conv(self, x, s)

        def probe_tr(self, x, s):
            probe.next = (1, self.convtr.out_channels, self._kernel_size - self._stride)
            return seen_tr(self, x, s)

        StreamingConv1d.forward, StreamingConvTranspose1d.forward = probe_conv, probe_tr
        dec = Decoder(lm, mimi, dt.context)
        lat = torch.zeros(1, 2, lm.ldim)
        orig = Decoder.forward

        def run_probe():
            x = (lat * lm.emb_std + lm.emb_mean).transpose(1, 2)
            BUS.update(conv=probe, conv_new=[], past=dpast, new=[], offset=torch.tensor(0))
            emb = mimi.upsample(mimi.quantizer(x), {})
            BUS["mask"] = causal(emb.transpose(1, 2), dpast, dt.context)
            mimi.decoder(mimi.decoder_transformer(emb, {})[0], {})

        run_probe()
        StreamingConv1d.forward, StreamingConvTranspose1d.forward = conv, conv_transpose
        assert Decoder.forward is orig
        states = [torch.zeros(s) for s in shapes]
        names = [f"c{i}" for i in range(len(states))]
        torch.onnx.export(
            dec, (lat, torch.tensor(0), dpast, *states), str(out / "decoder.onnx"),
            input_names=["latent", "offset", "past", *names],
            output_names=["wav", "new", *(f"n_{n}" for n in names)],
            dynamic_axes={"latent": {1: "t"}, "past": {3: "p"}, "new": {3: "n"},
                          "wav": {2: "s"}},
            opset_version=17, dynamo=False,
        )  # fmt: skip

    quantize_dynamic(
        out / "speaker_f32.onnx", out / "speaker.onnx",
        weight_type=QuantType.QInt8, op_types_to_quantize=["MatMul", "Gemm"], per_channel=True,
    )  # fmt: skip

    from huggingface_hub import hf_hub_download

    shutil.copy(hf_hub_download(REPO, "tokenizer.model", revision=REVISION), out)
    (out / "config.json").write_text(
        json.dumps(
            {
                "source": f"{REPO}@{REVISION}",
                "license": "CC-BY-4.0",
                "sample_rate": m.sample_rate,
                "latent_dim": lm.ldim,
                "bos": lm.bos_emb.detach().tolist(),
                "temperature": m.temp,
                "eos_threshold": m.eos_threshold,
                "min_frames": m._MIN_FRAMES_BEFORE_EOS,
                "tokens_per_second": m._TOKENS_PER_SECOND_ESTIMATE,
                "padding_s": m._GEN_SECONDS_PADDING,
                "frame_rate": m.config.mimi.frame_rate,
                "decoder_step": int(mimi.encoder_frame_rate / mimi.frame_rate),
                "decoder_context": dt.context,
                "decoder_past": [len(dt.layers), 2, 1, 0, attn.num_heads, attn.dim_per_head],
                "decoder_states": [list(s) for s in shapes],
            }
        ),
        encoding="utf-8",
    )
    (out / "NOTICE.txt").write_text(
        "Pocket TTS Korean 100M Distilled (ummjevel) - CC BY 4.0\n"
        "Based on Kyutai Pocket TTS (CC BY 4.0) - https://huggingface.co/kyutai/pocket-tts\n"
        "Changes: converted to ONNX, weights quantized to int8.\n"
        "https://creativecommons.org/licenses/by/4.0/\n",
        encoding="utf-8",
    )
    sums = {
        str(p.relative_to(out)).replace("\\", "/"): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(out.rglob("*"))
        if p.is_file() and p.name not in ("speaker_f32.onnx", "SHA256.json")
    }
    (out / "SHA256.json").write_text(json.dumps(sums, indent=1), encoding="utf-8")
    for p in sorted(out.rglob("*")):
        if p.is_file():
            print(round(p.stat().st_size / 1e6, 1), "MB", p.name)


if __name__ == "__main__":
    main()
