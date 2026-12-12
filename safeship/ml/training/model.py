"""Shared PyTorch architecture for Experiment F: Multi-Task Pair Encoder.

Wraps a compact multilingual Transformer encoder (`MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli`)
with `[CLS] || masked_mean_pool` representation and three joint classification heads:
- `relevance` (6 classes)
- `permission_language` (7 classes)
- `intent` (13 classes)

Designed strictly with standard ONNX-compatible operations for clean FP32 export
and ONNX Runtime INT8 dynamic quantization.
"""

from __future__ import annotations

import torch
import torch.nn as nn
from transformers import AutoConfig, AutoModel

from ml.adapters.base import INTENT_LABELS, PERMISSION_LABELS, RELEVANCE_LABELS


class MultiTaskSafeShipModel(nn.Module):
    """Joint multi-task sequence-pair classifier over (user_request, action_description)."""

    def __init__(
        self,
        backbone_id: str,
        *,
        num_relevance: int = len(RELEVANCE_LABELS),
        num_permission: int = len(PERMISSION_LABELS),
        num_intent: int = len(INTENT_LABELS),
        dropout: float = 0.15,
        local_files_only: bool = True,
        from_config_only: bool = False,
        config_dict: dict | None = None,
    ) -> None:
        super().__init__()
        self.backbone_id = backbone_id
        if from_config_only and config_dict is not None:
            from transformers import CONFIG_MAPPING

            model_type = config_dict.get("model_type", "xlm-roberta")
            cfg_cls = CONFIG_MAPPING[model_type]
            self.backbone_config = cfg_cls.from_dict(config_dict)
            self.encoder = AutoModel.from_config(self.backbone_config)
        else:
            self.backbone_config = AutoConfig.from_pretrained(
                backbone_id, local_files_only=local_files_only
            )
            self.encoder = AutoModel.from_pretrained(
                backbone_id,
                config=self.backbone_config,
                local_files_only=local_files_only,
            )

        hidden_size = int(self.backbone_config.hidden_size)
        pooled_dim = hidden_size * 2
        self.norm = nn.LayerNorm(pooled_dim)
        self.dropout = nn.Dropout(dropout)
        self.relevance_head = nn.Linear(pooled_dim, num_relevance)
        self.permission_head = nn.Linear(pooled_dim, num_permission)
        self.intent_head = nn.Linear(pooled_dim, num_intent)

    def forward(
        self,
        input_ids: torch.Tensor,
        attention_mask: torch.Tensor,
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        outputs = self.encoder(input_ids=input_ids, attention_mask=attention_mask)
        hidden = outputs.last_hidden_state  # [B, L, H]

        cls_repr = hidden[:, 0, :]
        mask_f = attention_mask.unsqueeze(-1).to(hidden.dtype)
        summed = torch.sum(hidden * mask_f, dim=1)
        denom = torch.clamp(mask_f.sum(dim=1), min=1e-6)
        mean_repr = summed / denom

        pooled = torch.cat([cls_repr, mean_repr], dim=-1)
        pooled = self.dropout(self.norm(pooled))

        rel_logits = self.relevance_head(pooled)
        perm_logits = self.permission_head(pooled)
        int_logits = self.intent_head(pooled)
        return rel_logits, perm_logits, int_logits
