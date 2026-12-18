import inspect
import os
from enum import Enum
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from lib.core.model_names import (
    PROVIDER_KEY_SETTINGS,
    ROUTABLE_PROVIDERS,
    split_provider,
)


class LogLevel(str, Enum):
    DEBUG = 'DEBUG'
    INFO = 'INFO'
    WARNING = 'WARNING'
    ERROR = 'ERROR'


class Env(BaseSettings):
    model_config = SettingsConfigDict(env_file=os.environ.get('ENV_FILE', '.env'))

    NCBI_API_KEY: Optional[str] = None
    NCBI_EMAIL: Optional[str] = None

    # The SpliceAI Lookup that Variant Annotation asks for splice scores
    # (lib/agents/variant_annotation_agent.py). The default is the public
    # API, which allows several requests a minute per user, so each worker
    # process spaces its calls SPLICEAI_LOOKUP_MIN_INTERVAL_S apart. A
    # self-hosted instance (docker image weisburd/spliceai-38) has no limit:
    # point the URL at it and set the interval to 0.
    SPLICEAI_LOOKUP_URL: str = 'https://spliceai-38-xwkwwwxdwq-uc.a.run.app'
    SPLICEAI_LOOKUP_MIN_INTERVAL_S: float = 10.0

    # Model selection: LiteLLM-style '<provider>/<model>' names, prefix
    # required ('openai/gpt-5.6-luna', 'anthropic/claude-sonnet-5').
    # 'openai/' goes to the agents SDK's default provider, 'anthropic/'
    # through LiteLLM -- see lib/agents/model_factory.py.
    # EXTRACTION_MODEL is what every agent that reads the paper (or decides
    # over what was read from it) runs on. LINKING_MODEL is for the two
    # ontology-linking agents (HPO, MONDO), which read a short extracted
    # phrase and choose among candidates their tools return: many calls per
    # paper, each small, where a cheaper model holds up (the Haiku 5.5 trial:
    # HPO links matched Sonnet's on 66 of 68 shared phenotypes) and where the
    # paper-reading agents' failures (skipped pedigree members, a cohort-wide
    # method applied to some subjects) do not arise.
    EXTRACTION_MODEL: str = 'openai/gpt-5.6-luna'
    LINKING_MODEL: str = 'openai/gpt-5.6-luna'
    # The cheaper model a curator can pick for one run from the Rerun dialog
    # ("Quick run"): every agent EXTRACTION_MODEL covers runs on it for that
    # task and the tasks it triggers (tasks.budget_model). Unset, a quick run
    # is an ordinary run, so the box is safe before a deployment configures
    # one. dev-caa sets Haiku 5.5, which the 2026-10 trial found matched
    # Sonnet on most papers and missed pedigree members on the hardest
    # (CLAUDE.md, LINKING_MODEL).
    EXTRACTION_BUDGET_MODEL: Optional[str] = None
    VLM_MODEL: str = 'openai/gpt-5.6-sol'
    # Separate from EXTRACTION_MODEL so chat's model choice (interactive,
    # latency-sensitive) can move independently of extraction's.
    CHAT_MODEL: str = 'anthropic/claude-opus-5'
    OPENAI_API_KEY: Optional[str] = None
    ANTHROPIC_API_KEY: Optional[str] = None
    LOG_LEVEL: LogLevel = LogLevel.INFO

    # The worker shards the tasks table by paper: a worker process owns the
    # tasks of the papers whose id % WORKER_COUNT is its WORKER_ID, and reads
    # or writes no other row (lib/bin/worker.py, shard_filter). The defaults
    # are one worker that owns everything, which is what a developer runs;
    # the deployment runs WORKER_COUNT instances of worker@.service, each with
    # its instance number as WORKER_ID (infrastructure/ansible/playbook.yml,
    # worker_count). Every worker must be started with the same WORKER_COUNT,
    # or two of them own one paper's tasks and run them twice.
    WORKER_ID: int = 0
    WORKER_COUNT: int = 1

    # SMTP (optional — if unset, registration emails are logged but not sent)
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USER: Optional[str] = None
    SMTP_PASSWORD: Optional[str] = None
    SMTP_FROM: str = 'noreply@localhost'

    # Auth / JWT
    JWT_SECRET_KEY: str = Field(...)
    JWT_ALGORITHM: str = 'HS256'
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24

    # The PDF parsing service: base URL of the docling-serve instance on a Cloud
    # Run GPU (infrastructure/terraform/pdf-parsing). Set, the worker's PDF
    # Parsing step sends each PDF there instead of running Docling's models in
    # this process (lib/misc/pdf/remote.py); unset, the parse is local as before.
    PDF_PARSING_SERVICE_URL: Optional[str] = None
    # The bucket the PDF and the converted document pass through (neither
    # travels in an HTTP body); the stack's `exchange_bucket` output. Required
    # with the URL.
    PDF_PARSING_EXCHANGE_BUCKET: Optional[str] = None

    # Directories
    CAA_ROOT: str = '/var/caa'
    SQLLITE_DIR: str = 'sqllite'
    # Everything kept per paper: the uploaded files, the parsed and anchored
    # text, table and figure images, the thumbnail and extraction snapshots
    # (layout in lib/misc/pdf/paths.py).
    DOCUMENTS_DIR: str = 'documents'
    REFERENCE_DATA_DIR: str = 'reference_data'

    # Reference data
    MONDO_ONTOLOGY_URL: str = 'https://purl.obolibrary.org/obo/mondo.json'
    HPO_ONTOLOGY_URL: str = 'https://github.com/obophenotype/human-phenotype-ontology/releases/latest/download/hp.json'

    # UI->API
    API_ENDPOINT: str = 'localhost:8000'
    PROTOCOL: str = 'http://'

    # API allowed origins
    CORS_ALLOWED_ORIGINS: str = 'http://localhost:8501'  # Comma-separated list

    # Feature Flags
    SKIP_DATA_MIGRATIONS: bool = False
    # The API runs `alembic upgrade head` as it starts. dev-caa turns this off and
    # migrates with bin/migrate (lib/bin/migrate.py) while everything is stopped,
    # backing up first; the API then refuses to start on a database not at head.
    MIGRATE_ON_STARTUP: bool = True

    @model_validator(mode='after')
    def validate_worker_shard(self) -> 'Env':
        if self.WORKER_COUNT < 1:
            raise ValueError('WORKER_COUNT must be at least 1')
        if not 0 <= self.WORKER_ID < self.WORKER_COUNT:
            raise ValueError(
                f'WORKER_ID must be between 0 and WORKER_COUNT - 1 '
                f'({self.WORKER_COUNT - 1}), got {self.WORKER_ID}'
            )
        return self

    @model_validator(mode='after')
    def validate_ncbi_settings(self) -> 'Env':
        if self.NCBI_API_KEY and not self.NCBI_EMAIL:
            raise ValueError('If NCBI_API_KEY is specified, NCBI_EMAIL is required.')
        return self

    @model_validator(mode='after')
    def validate_pdf_parsing_service(self) -> 'Env':
        if self.PDF_PARSING_SERVICE_URL and not self.PDF_PARSING_EXCHANGE_BUCKET:
            raise ValueError(
                'PDF_PARSING_EXCHANGE_BUCKET is required with PDF_PARSING_SERVICE_URL'
            )
        return self

    @model_validator(mode='after')
    def validate_models(self) -> 'Env':
        """Each configured model must name a routable provider and have its key.

        Checking routability here is what makes a bad provider fail loudly: it
        raises at settings load, before any agent exists. Left to resolve_model,
        the same error reaches the vision tools inside a function_tool body,
        where the SDK's default handler turns it into text for the model and the
        run persists a plausible-looking empty result instead of failing.
        """
        for setting, model in (
            ('EXTRACTION_MODEL', self.EXTRACTION_MODEL),
            ('EXTRACTION_BUDGET_MODEL', self.EXTRACTION_BUDGET_MODEL),
            ('LINKING_MODEL', self.LINKING_MODEL),
            ('VLM_MODEL', self.VLM_MODEL),
            ('CHAT_MODEL', self.CHAT_MODEL),
        ):
            if model is None:
                continue  # the one optional model: unset means EXTRACTION_MODEL
            provider, _ = split_provider(model)
            if provider not in ROUTABLE_PROVIDERS:
                supported = ', '.join(sorted(ROUTABLE_PROVIDERS))
                raise ValueError(
                    f'{setting}={model!r} names provider {provider!r}, which has '
                    f'no route yet. Supported: {supported}.'
                )
            key_setting = PROVIDER_KEY_SETTINGS[provider]
            if not getattr(self, key_setting):
                raise ValueError(f'{setting}={model!r} requires {key_setting}.')
        return self

    @field_validator('NCBI_EMAIL', mode='after')
    def encode_email(cls, v: Optional[str]) -> Optional[str]:
        # Avoid quoting None
        return quote(v) if v else v

    @property
    def sqlite_dir(self) -> Path:
        return Path(self.CAA_ROOT) / self.SQLLITE_DIR

    @property
    def documents_dir(self) -> Path:
        return Path(self.CAA_ROOT) / self.DOCUMENTS_DIR

    @property
    def reference_data_dir(self) -> Path:
        return Path(self.CAA_ROOT) / self.REFERENCE_DATA_DIR

    def init_dirs(self) -> None:
        root = Path(self.CAA_ROOT)
        if not root.is_absolute():
            raise RuntimeError(f'CAA_ROOT must be an absolute path: {root}')
        root.mkdir(parents=True, exist_ok=True)
        for name, prop in inspect.getmembers(
            type(self), lambda x: isinstance(x, property)
        ):
            if name.endswith('_dir'):
                path = getattr(self, name)
                if isinstance(path, Path):
                    path.mkdir(parents=True, exist_ok=True)


env = Env()  # type: ignore[call-arg]
env.init_dirs()
