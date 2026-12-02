"""Esquema das tabelas da planilha de assistência."""

import re
import unicodedata


OPERATIONS_SHEET = "agendamentos"
SUPPORT_SHEET = "suporte"
IMPORTS_SHEET = "importacoes"
OPERATION_META = ("registro_id", "tipo_registro", "empresa", "origem_registro", "linha_origem")
SUPPORT_META = ("tipo_registro", "origem_registro", "linha_origem")
IMPORT_COLUMNS = ("importado_em", "fonte", "arquivo", "inseridos", "atualizados", "ignorados", "rejeitados")
NEXTQS_SOURCE = "NextQS"
TIFLUX_SOURCE = "Tiflux"


class InvalidImport(ValueError):
    def __init__(self, message, rejected=None):
        super().__init__(message)
        self.rejected = rejected


def internal_name(header: str) -> str:
    text = unicodedata.normalize("NFKD", header.casefold()).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")
