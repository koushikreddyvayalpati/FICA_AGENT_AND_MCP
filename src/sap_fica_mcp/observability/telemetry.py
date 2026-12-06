import json
import logging
from opentelemetry import metrics, trace

meter = metrics.get_meter("sap_fica_mcp")
tracer = trace.get_tracer("sap_fica_mcp")
latency = meter.create_histogram("fica.request.duration", unit="s")
size = meter.create_histogram("fica.sap.response.size", unit="By")
events = meter.create_counter("fica.events")
availability = meter.create_up_down_counter("fica.sap.inflight")


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps({"level": record.levelname, "event": record.getMessage()})


def configure() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JSONFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    for name in ("httpx", "httpcore", "mcp"):
        logging.getLogger(name).setLevel(logging.WARNING)
