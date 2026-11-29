"""FastAPI entry point and v1 contract publication."""

import json
from copy import deepcopy

from fastapi import FastAPI
from pydantic.json_schema import models_json_schema

from .contracts.domain import ApiError, Event, Evidence, GraphRecord, Health, Project, Snapshot, Task, Usage

app = FastAPI(title="GraphSync", version="1.0.0")


@app.get("/api/v1/health", response_model=Health)
def health() -> Health:
    return Health()


def contract_openapi() -> dict:
    """Publish shared wire types independently of route implementation order."""
    schema = deepcopy(app.openapi())
    models = (ApiError, Event, Evidence, GraphRecord, Project, Snapshot, Task, Usage)
    _, definitions = models_json_schema(
        [(model, "serialization") for model in models], ref_template="#/components/schemas/{model}"
    )
    schema["components"]["schemas"].update(definitions["$defs"])
    return schema


if __name__ == "__main__":
    print(json.dumps(contract_openapi(), indent=2))
