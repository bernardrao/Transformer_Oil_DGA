"""
时序Transformer诊断模型，对应任务2.2 算法3。

依赖：pip install torch --break-system-packages

模型输入是任务2.1特征提取后的多变量时间序列（不是原始高频波形），
形状约定为 (batch, time_steps, n_features)。

超参数（窗口长度、patch长度、层数等）都放在 MODEL_CONFIG 里，
是需要你结合实际采样率/现场数据规模去调的部分，当前给的是常见起始值。
"""

from dataclasses import dataclass, field
from typing import List

import numpy as np
import torch
import torch.nn as nn


@dataclass
class TransformerConfig:
    n_features: int = 8          # TODO: 按实际接入的特征通道数调整
                                  # （如 甲烷/乙炔/CO/CO2/油温/铁芯电流/夹件电流/微水）
    window_size: int = 288       # TODO: 时间窗口长度，288 = 72小时 @ 15分钟采样，按现场采样率调整
    stride: int = 12             # TODO: 滑动步长
    patch_len: int = 16          # TODO: patch切分长度，需能整除window_size
    d_model: int = 64
    n_heads: int = 4
    n_layers: int = 2
    n_classes: int = 6           # TODO: 故障类别数（含"正常"），需与FAULT标签体系对齐
    class_names: List[str] = field(
        default_factory=lambda: ["正常", "过热", "局部放电", "电弧放电", "绝缘老化", "其他"]
    )  # TODO: 与实际故障标签体系保持一致


MODEL_CONFIG = TransformerConfig()


def make_windows(data: np.ndarray, window_size: int, stride: int) -> np.ndarray:
    """
    时间序列滑动窗口切分。

    参数
    ----
    data : np.ndarray, 形状 (T, F)
        任务2.1处理后的多变量时间序列。
    window_size, stride : int
        窗口长度与滑动步长。

    返回
    ----
    np.ndarray, 形状 (n_windows, window_size, F)
    """
    n_steps, _ = data.shape
    windows = []
    for start in range(0, n_steps - window_size + 1, stride):
        windows.append(data[start:start + window_size])
    return np.stack(windows, axis=0) if windows else np.empty((0, window_size, data.shape[1]))


class TimeSeriesTransformer(nn.Module):
    """PatchTST风格的时序分类/异常检测Transformer（非NLP transformer）。"""

    def __init__(self, config: TransformerConfig = MODEL_CONFIG):
        super().__init__()
        self.config = config
        assert config.window_size % config.patch_len == 0, \
            "window_size 必须能被 patch_len 整除，请调整 TransformerConfig。"

        self.n_patches = config.window_size // config.patch_len
        patch_input_dim = config.patch_len * config.n_features

        self.patch_embed = nn.Linear(patch_input_dim, config.d_model)
        self.pos_embed = nn.Parameter(torch.zeros(1, self.n_patches, config.d_model))

        encoder_layer = nn.TransformerEncoderLayer(
            d_model=config.d_model,
            nhead=config.n_heads,
            batch_first=True,
        )
        self.encoder = nn.TransformerEncoder(encoder_layer, num_layers=config.n_layers)
        self.classifier = nn.Linear(config.d_model, config.n_classes)

    def encode(self, x: torch.Tensor) -> torch.Tensor:
        """返回池化后的隐层表示（供 fusion.py 拼接使用），不经过最终分类层。"""
        b, t, f = x.shape
        x = x[:, : self.n_patches * self.config.patch_len]
        x = x.reshape(b, self.n_patches, self.config.patch_len * f)
        x = self.patch_embed(x) + self.pos_embed
        x = self.encoder(x)
        return x.mean(dim=1)  # (batch, d_model)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """完整前向：输出各故障类别的logits。"""
        pooled = self.encode(x)
        return self.classifier(pooled)


if __name__ == "__main__":
    cfg = MODEL_CONFIG
    model = TimeSeriesTransformer(cfg)

    # 用随机数据跑通一次前向，验证网络结构没有写错
    dummy = torch.randn(4, cfg.window_size, cfg.n_features)  # batch=4
    logits = model(dummy)
    probs = torch.softmax(logits, dim=-1)
    print("输出logits形状:", logits.shape)
    print("示例概率分布:", dict(zip(cfg.class_names, probs[0].tolist())))
