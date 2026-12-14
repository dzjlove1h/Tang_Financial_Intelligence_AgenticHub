"""Configuration for manual evidence preparation. No cloud client is constructed."""

import os
from dataclasses import dataclass, field
from uuid import UUID


@dataclass(frozen=True)
class AnalysisSettings:
    mode: str
    scope: str
    glm_model: str
    glm_base_url: str
    glm_api_key: str = field(repr=False)
    glm_enabled: bool
    native_video: bool
    cross_check: bool

    @classmethod
    def from_env(cls) -> "AnalysisSettings":
        """Load server settings. Missing credentials and switches are inert."""
        return cls(
            mode=os.getenv("DP_MM_MODE", "off"),
            scope=os.getenv("DP_MM_ALLOWLIST", ""),
            glm_model=os.getenv("DP_GLM_MODEL", "glm-5.3-flash"),
            glm_base_url=os.getenv("DP_GLM_BASE_URL", ""),
            glm_api_key=os.getenv("GLM_API_KEY", ""),
            glm_enabled=os.getenv("DP_GLM_ENABLED") == "true",
            native_video=os.getenv("DP_MM_NATIVE_VIDEO") == "true",
            cross_check=os.getenv("DP_MM_CROSS_CHECK") == "true",
        )

    def permits(self, source_id: UUID, content_id: UUID, version: int) -> bool:
        """Accept exact version triples only. Wildcards and automatic modes are unsupported."""
        return self.mode == "manual_allowlist" and f"{source_id}/{content_id}/{version}" in {
            entry.strip() for entry in self.scope.split(",")
        }
