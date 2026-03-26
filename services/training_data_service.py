import json
import os
from datetime import datetime, timezone


class TrainingDataLogger:
    def __init__(self, base_dir="training_data"):
        self.base_dir = base_dir
        os.makedirs(self.base_dir, exist_ok=True)
        self.events_path = os.path.join(self.base_dir, "events.jsonl")

    def log_event(self, event_type, payload):
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            **payload,
        }
        with open(self.events_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def log_generation(self, **payload):
        self.log_event("project_generation", payload)

    def log_update(self, **payload):
        self.log_event("project_update", payload)

    def log_failure(self, **payload):
        self.log_event("project_failure", payload)
