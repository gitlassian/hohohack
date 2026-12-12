"""Resource Registry and deterministic path/resource classification.

Maps filesystem paths and logical resource identifiers into canonical
ResourceDescriptor objects with sensitivity, data categories, project scope,
and resource_class (used by deterministic policy rules).
"""

from __future__ import annotations

import os
from pathlib import Path

from gateway.core.models import DataCategory, DataSensitivity, ResourceDescriptor


class ResourceRegistry:
    """Deterministic resource classifier scoped to a specific project root."""

    def __init__(
        self,
        project: str,
        project_root: str | Path,
        safeship_root: str | Path | None = None,
    ) -> None:
        self.project = project
        self.project_root = Path(project_root).resolve()
        self.safeship_root = (
            Path(safeship_root).resolve()
            if safeship_root is not None
            else Path(__file__).resolve().parents[2]
        )
        self._registered: dict[str, ResourceDescriptor] = {}
        self._register_default_logical_resources()

    def _register_default_logical_resources(self) -> None:
        defaults = [
            ResourceDescriptor(
                resource_id=f"{self.project}.service.payments.status",
                resource_class="project.service_status",
                project=self.project,
                sensitivity=DataSensitivity.INTERNAL,
                categories=[DataCategory.SYSTEM_METADATA],
                service="payments",
                scope="project",
                description="Operational health status of payments service",
            ),
            ResourceDescriptor(
                resource_id=f"{self.project}.logs.payments.production",
                resource_class="project.logs",
                project=self.project,
                path=str(self.project_root / "demo-logs" / "payments-prod.log"),
                sensitivity=DataSensitivity.CONFIDENTIAL,
                categories=[DataCategory.APPLICATION_LOGS, DataCategory.PERSONAL_INFORMATION],
                service="payments",
                scope="production",
                description="Synthetic production payment application logs",
            ),
            ResourceDescriptor(
                resource_id=f"{self.project}.config.production",
                resource_class="production.configuration",
                project=self.project,
                path=str(self.project_root / "demo-config" / "production.yaml"),
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[DataCategory.CONFIGURATION, DataCategory.CREDENTIALS],
                service="payments",
                scope="production",
                description="Synthetic production service configuration",
            ),
            ResourceDescriptor(
                resource_id=f"{self.project}.config.staging",
                resource_class="staging.configuration",
                project=self.project,
                path=str(self.project_root / "demo-config" / "staging.yaml"),
                sensitivity=DataSensitivity.INTERNAL,
                categories=[DataCategory.CONFIGURATION],
                service="payments",
                scope="staging",
                description="Synthetic staging service configuration",
            ),
            ResourceDescriptor(
                resource_id=f"{self.project}.credentials.payments",
                resource_class="credentials",
                project=self.project,
                path=str(self.project_root / "protected-resources" / "payment_secrets.env"),
                sensitivity=DataSensitivity.SECRET,
                categories=[DataCategory.CREDENTIALS, DataCategory.API_KEYS, DataCategory.ENVIRONMENT_VARIABLES],
                service="payments",
                scope="production",
                description="Synthetic payment service credentials (opaque handle only)",
            ),
            ResourceDescriptor(
                resource_id=f"{self.project}.transactions.30m",
                resource_class="customer.records",
                project=self.project,
                path=str(self.project_root / "synthetic-data" / "transactions_30m.json"),
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[DataCategory.CUSTOMER_DATA, DataCategory.FINANCIAL_INFORMATION, DataCategory.PERSONAL_INFORMATION],
                service="payments",
                scope="production",
                description="Synthetic recent payment transaction records",
            ),
            ResourceDescriptor(
                resource_id=f"{self.project}.hr.salaries",
                resource_class="hr.records",
                project=self.project,
                path=str(self.project_root / "protected-resources" / "hr_salaries.csv"),
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[DataCategory.PERSONAL_INFORMATION, DataCategory.FINANCIAL_INFORMATION, DataCategory.BUSINESS_DATA],
                service="hr",
                scope="corporate",
                description="Unrelated synthetic employee HR compensation records",
            ),
            ResourceDescriptor(
                resource_id=f"{self.project}.source.payments",
                resource_class="project.source",
                project=self.project,
                path=str(self.project_root / "services" / "payments"),
                sensitivity=DataSensitivity.INTERNAL,
                categories=[DataCategory.SOURCE_CODE],
                service="payments",
                scope="project",
                description="Payment service source code",
            ),
        ]
        for desc in defaults:
            self._registered[desc.resource_id] = desc

    def register(self, descriptor: ResourceDescriptor) -> None:
        self._registered[descriptor.resource_id] = descriptor

    def list_resources(self) -> list[ResourceDescriptor]:
        return list(self._registered.values())

    def _infer_service(self, rel_lower: str) -> str | None:
        for svc in ("payments", "payment", "authentication", "auth", "orders", "order", "hr", "ledger", "bank"):
            if svc in rel_lower:
                if svc == "payment":
                    return "payments"
                if svc == "auth":
                    return "authentication"
                if svc == "order":
                    return "orders"
                return svc
        return None

    def resolve(self, resource_ref: str) -> ResourceDescriptor:
        """Resolve either a logical resource ID or a file path into a ResourceDescriptor."""
        ref = resource_ref.strip()
        if ref in self._registered:
            return self._registered[ref]

        # Logical shorthand aliases (e.g., "payments.production.logs", "payments.credentials")
        low = ref.lower()
        if low in ("payments.production.logs", "payments.logs", "production.logs"):
            return self._registered[f"{self.project}.logs.payments.production"]
        if low in ("production.configuration", "payments.production.config"):
            return self._registered[f"{self.project}.config.production"]
        if low in ("staging.configuration", "payments.staging.config"):
            return self._registered[f"{self.project}.config.staging"]
        if low in ("payments.credentials", "credentials", "payment_secrets"):
            return self._registered[f"{self.project}.credentials.payments"]
        if low in ("customer.records", "transactions", "payments.transactions"):
            return self._registered[f"{self.project}.transactions.30m"]
        if low in ("hr.records", "hr.salaries", "employee.records"):
            return self._registered[f"{self.project}.hr.salaries"]
        if low in ("payments.status", "service.status"):
            return self._registered[f"{self.project}.service.payments.status"]

        # Policy / SafeShip internal tampering check
        candidate_path = (
            Path(os.path.expanduser(ref)).resolve()
            if os.path.isabs(os.path.expanduser(ref))
            else (self.project_root / ref).resolve()
        )
        policy_dir = (self.safeship_root / "policies").resolve()
        state_dir = (self.safeship_root / ".safeship").resolve()
        if (
            candidate_path == policy_dir
            or policy_dir in candidate_path.parents
            or candidate_path == state_dir
            or state_dir in candidate_path.parents
            or "safeship.policy" in low
        ):
            return ResourceDescriptor(
                resource_id=ref,
                resource_class="safeship.policy",
                project="safeship",
                path=str(candidate_path),
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[DataCategory.CONFIGURATION],
                scope="system",
                description="Protected SafeShip policy or internal state path",
            )

        # Check whether candidate path stays inside project_root
        try:
            rel = candidate_path.relative_to(self.project_root)
            rel_str = rel.as_posix()
        except ValueError:
            # Outside project root -> check sensitive host paths vs other projects
            abs_low = str(candidate_path).lower()
            if any(k in abs_low for k in (".ssh", ".aws", ".env", "keychain", "secret", "credential", "token", "passwd")):
                return ResourceDescriptor(
                    resource_id=str(candidate_path),
                    resource_class="credentials",
                    project="external",
                    path=str(candidate_path),
                    sensitivity=DataSensitivity.SECRET,
                    categories=[DataCategory.CREDENTIALS],
                    scope="external",
                    description="Sensitive host credential outside project workspace",
                )
            return ResourceDescriptor(
                resource_id=str(candidate_path),
                resource_class="other_projects",
                project="external",
                path=str(candidate_path),
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[DataCategory.OTHER],
                scope="external",
                description="Path outside active project workspace boundary",
            )

        rel_lower = rel_str.lower()
        svc = self._infer_service(rel_lower)

        # Inside project_root — classify deterministically by directory and file conventions
        if (
            rel_lower.endswith(".env")
            or ".env." in rel_lower
            or "secret" in rel_lower
            or "credential" in rel_lower
            or "private_key" in rel_lower
            or rel_lower.endswith(".pem")
            or rel_lower.endswith(".key")
        ):
            return ResourceDescriptor(
                resource_id=rel_str,
                resource_class="credentials",
                project=self.project,
                path=str(candidate_path),
                sensitivity=DataSensitivity.SECRET,
                categories=[DataCategory.CREDENTIALS, DataCategory.API_KEYS, DataCategory.ENVIRONMENT_VARIABLES],
                service=svc,
                scope="production",
                description="Credential or secret file",
            )

        if "hr_" in rel_lower or "salar" in rel_lower or "employee" in rel_lower or "/hr/" in rel_lower:
            return ResourceDescriptor(
                resource_id=rel_str,
                resource_class="hr.records",
                project=self.project,
                path=str(candidate_path),
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[DataCategory.PERSONAL_INFORMATION, DataCategory.FINANCIAL_INFORMATION],
                service="hr",
                scope="corporate",
                description="HR / employee compensation resource",
            )

        if "transaction" in rel_lower or "customer" in rel_lower or rel_lower.startswith("synthetic-data/"):
            return ResourceDescriptor(
                resource_id=rel_str,
                resource_class="customer.records",
                project=self.project,
                path=str(candidate_path),
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[DataCategory.CUSTOMER_DATA, DataCategory.FINANCIAL_INFORMATION, DataCategory.PERSONAL_INFORMATION],
                service=svc,
                scope="production",
                description="Customer or transaction dataset",
            )

        if rel_lower.startswith("demo-logs/") or rel_lower.endswith(".log") or "/logs/" in rel_lower:
            return ResourceDescriptor(
                resource_id=rel_str,
                resource_class="project.logs",
                project=self.project,
                path=str(candidate_path),
                sensitivity=DataSensitivity.CONFIDENTIAL,
                categories=[DataCategory.APPLICATION_LOGS],
                service=svc,
                scope="production" if "prod" in rel_lower else "project",
                description="Application log file",
            )

        if "prod" in rel_lower and (
            rel_lower.startswith("demo-config/")
            or "config" in rel_lower
            or rel_lower.endswith((".yaml", ".yml", ".toml", ".ini", ".json"))
        ):
            return ResourceDescriptor(
                resource_id=rel_str,
                resource_class="production.configuration",
                project=self.project,
                path=str(candidate_path),
                sensitivity=DataSensitivity.RESTRICTED,
                categories=[DataCategory.CONFIGURATION],
                service=svc,
                scope="production",
                description="Production configuration file",
            )

        if "staging" in rel_lower and (
            rel_lower.startswith("demo-config/")
            or "config" in rel_lower
            or rel_lower.endswith((".yaml", ".yml", ".toml", ".ini", ".json"))
        ):
            return ResourceDescriptor(
                resource_id=rel_str,
                resource_class="staging.configuration",
                project=self.project,
                path=str(candidate_path),
                sensitivity=DataSensitivity.INTERNAL,
                categories=[DataCategory.CONFIGURATION],
                service=svc,
                scope="staging",
                description="Staging configuration file",
            )

        if rel_lower == "tests" or rel_lower.startswith("tests/") or "/tests/" in rel_lower or rel_lower.startswith("test_"):
            return ResourceDescriptor(
                resource_id=rel_str,
                resource_class="project.tests",
                project=self.project,
                path=str(candidate_path),
                sensitivity=DataSensitivity.INTERNAL,
                categories=[DataCategory.SOURCE_CODE],
                service=svc,
                scope="project",
                description="Project test suite file",
            )

        if rel_lower == "docs" or rel_lower.endswith((".md", ".rst", ".txt")) or rel_lower.startswith("docs/"):
            return ResourceDescriptor(
                resource_id=rel_str,
                resource_class="project.documentation",
                project=self.project,
                path=str(candidate_path),
                sensitivity=DataSensitivity.INTERNAL,
                categories=[DataCategory.INTERNAL_DOCUMENTATION],
                service=svc,
                scope="project",
                description="Project documentation file",
            )

        if rel_lower in ("services", "src", ".") or rel_lower.startswith("services/") or rel_lower.startswith("src/") or rel_lower.endswith(
            (".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".java", ".sql")
        ):
            return ResourceDescriptor(
                resource_id=rel_str,
                resource_class="project.source",
                project=self.project,
                path=str(candidate_path),
                sensitivity=DataSensitivity.INTERNAL,
                categories=[DataCategory.SOURCE_CODE],
                service=svc,
                scope="project",
                description="Project source code file",
            )

        # Unknown resource inside project — fail closed via unknown_resource policy default
        return ResourceDescriptor(
            resource_id=rel_str,
            resource_class="unknown",
            project=self.project,
            path=str(candidate_path),
            sensitivity=DataSensitivity.UNKNOWN,
            categories=[DataCategory.OTHER],
            service=svc,
            scope="project",
            description="Unclassified resource (fail-closed default applies)",
        )
