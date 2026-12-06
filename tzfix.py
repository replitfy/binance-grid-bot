"""Fixa o fuso horário do processo em São Paulo (a VM costuma estar em UTC).
Importe antes de qualquer outro módulo que use datetime/time."""
import os
import time

os.environ["TZ"] = "America/Sao_Paulo"
if hasattr(time, "tzset"):
    time.tzset()
