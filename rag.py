import os

import chromadb


_client = chromadb.Client()
_collection = _client.get_or_create_collection(name="project_code")
_model = None
_model_error = None


def _get_model():
    global _model, _model_error
    if _model_error is not None:
        raise RuntimeError(_model_error)
    if _model is None:
        try:
            from sentence_transformers import SentenceTransformer

            _model = SentenceTransformer("all-MiniLM-L6-v2")
        except Exception as exc:
            _model_error = f"RAG model unavailable: {exc}"
            raise RuntimeError(_model_error) from exc
    return _model


def split_text(text, chunk_size=500):
    return [text[i : i + chunk_size] for i in range(0, len(text), chunk_size)]


def index_project(project_folder):
    try:
        model = _get_model()
    except Exception as exc:
        print(f"RAG indexing skipped: {exc}")
        return

    documents = []
    ids = []
    metadatas = []
    normalized_folder = os.path.abspath(project_folder)

    for root, _, files in os.walk(project_folder):
        for file in files:
            path = os.path.join(root, file)
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    text = handle.read()
            except OSError:
                continue

            for index, chunk in enumerate(split_text(text)):
                documents.append(chunk)
                ids.append(f"{normalized_folder}:{path}:{index}")
                metadatas.append({"project_folder": normalized_folder, "path": os.path.abspath(path)})

    if not documents:
        return

    embeddings = model.encode(documents).tolist()
    _collection.upsert(documents=documents, embeddings=embeddings, ids=ids, metadatas=metadatas)
    print("Project indexed")


def retrieve_context(project_folder, query, k=5):
    try:
        model = _get_model()
    except Exception as exc:
        print(f"RAG retrieval skipped: {exc}")
        return ""

    normalized_folder = os.path.abspath(project_folder)
    query_embedding = model.encode([query]).tolist()
    results = _collection.query(
        query_embeddings=query_embedding,
        n_results=k,
        where={"project_folder": normalized_folder},
    )
    documents = results.get("documents", [[]])
    return "\n\n".join(documents[0]) if documents else ""
