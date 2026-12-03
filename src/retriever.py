"""
Retrieves relevant anime from ChromaDB based on a natural-language query,
then asks Gemini to reason over the retrieved entries and give a grounded,
explainable recommendation — citing actual anime titles instead of just
returning a similarity-ranked list.
"""

import os
from langchain_google_genai import ChatGoogleGenerativeAI
from dotenv import load_dotenv

from ingest import get_vectorstore

load_dotenv()

CHAT_MODEL = "gemini-2.5-flash"  # fast + free-tier friendly
TOP_K = 5  # how many anime chunks to retrieve per query


def _to_text(content) -> str:
    """Gemini can return .content as a plain string OR a list of content
    blocks. Always convert to a plain string."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            part if isinstance(part, str) else part.get("text", "")
            for part in content
        )
    return str(content)


def retrieve_anime(query: str, k: int = TOP_K):
    """Returns the top-k most relevant anime for a query, each with
    similarity score and source metadata. Over-fetches and deduplicates
    by title first, since a single anime can otherwise show up as
    multiple chunks and crowd out other relevant results."""
    vectorstore = get_vectorstore()
    raw_results = vectorstore.similarity_search_with_score(query, k=k * 4)

    seen_titles = {}
    for doc, score in raw_results:
        title = doc.metadata.get("title", "Unknown")
        if title not in seen_titles or score < seen_titles[title][1]:
            seen_titles[title] = (doc, score)

    deduped = sorted(seen_titles.values(), key=lambda x: x[1])  # lower score = more similar
    return deduped[:k]


def format_context(results) -> str:
    """Turns retrieved chunks into a clean context block for the LLM prompt."""
    blocks = []
    for doc, score in results:
        blocks.append(f"{doc.page_content}\n(Relevance score: {1 - score:.2f})")
    return "\n\n---\n\n".join(blocks)


def generate_answer(query: str, results) -> str:
    """Sends retrieved anime context + the user's question to Gemini
    and returns a grounded, explainable recommendation."""
    context = format_context(results)
    llm = ChatGoogleGenerativeAI(model=CHAT_MODEL, temperature=0.4)
    prompt = _build_prompt(query, context)
    response = llm.invoke(prompt)
    return _to_text(response.content)


def generate_answer_stream(query: str, results):
    """Same prompt/model as generate_answer, but yields text chunks as
    they arrive from Gemini instead of waiting for the full response.
    Used by the streaming /api/chat endpoint so the UI can show tokens
    as they're generated rather than one long blocking wait."""
    context = format_context(results)
    llm = ChatGoogleGenerativeAI(model=CHAT_MODEL, temperature=0.4)
    prompt = _build_prompt(query, context)

    for chunk in llm.stream(prompt):
        text = _to_text(chunk.content)
        if text:
            yield text


def _build_prompt(query: str, context: str) -> str:
    return (
        "You are an anime recommendation assistant. Answer the user's question "
        "using ONLY the anime information provided below. Always mention the "
        "specific anime titles you're recommending and briefly explain why each "
        "one fits the request. If none of the provided anime fit well, say so "
        "honestly instead of forcing a recommendation. Keep your answer focused "
        "and concise — a short paragraph or a few short bullet points, not an "
        "essay.\n\n"
        f"ANIME DATA:\n{context}\n\n"
        f"USER QUESTION: {query}\n\n"
        "ANSWER:"
    )


def ask(query: str, k: int = TOP_K) -> dict:
    """Main entry point: retrieve + generate, returns answer plus sources."""
    results = retrieve_anime(query, k=k)

    if not results:
        return {
            "answer": "I couldn't find any matching anime in the database. Try a different query.",
            "sources": []
        }

    answer = generate_answer(query, results)
    sources = [doc.metadata.get("title", "Unknown") for doc, _ in results]

    return {
        "answer": answer,
        "sources": sources
    }


if __name__ == "__main__":
    test_query = "Recommend something like Death Note but less dark"
    result = ask(test_query)
    print("ANSWER:\n", result["answer"])
    print("\nSOURCES:", result["sources"])