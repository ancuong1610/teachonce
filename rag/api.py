from fastapi import FastAPI
from pydantic import BaseModel, Field

from rag.service import search


app = FastAPI()


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    integrations: list[str] = Field(default_factory=list)
    limit: int = Field(default=3, ge=1, le=10)


@app.post("/rag/search")
def rag_search(request: SearchRequest):
    return {"results": search(request.query, request.integrations, request.limit)}
