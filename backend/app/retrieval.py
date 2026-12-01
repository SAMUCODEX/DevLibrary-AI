"""Read versioned library cards and match only requests they can cover."""

from __future__ import annotations

import ast
import hashlib
import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


_MAX_CATALOG_BYTES = 128 * 1024
_JS_DATA_TOKEN = re.compile(
    r"""(?P<quoted>"(?:[^"\\\r\n]|\\.)*"|'(?:[^'\\\r\n]|\\.)*')"""
    r'|(?P<key>\b[A-Za-z][A-Za-z0-9]*)(?=\s*:)|,(?=\s*[}\]])'
)
_QUESTION_WORDS = frozenset("""
    a al como con de del define defineme definen dime documentacion el en entre
    es explica explicame funciona
    funcionan la las lo los me muestra muestrame o para puedes que se significa
    sirve sobre son su un una usa usan usar uso y
""".split())
_GENERIC_TERMS = frozenset("""
    alinear argumentos arreglo arreglos branch bucle bucles centrar ciclo ciclos
    clase clases consola excepcion excepciones for funcion funciones iterar lambda
    lista listas metodo metodos parametro parametros rama ramas range recorrer
    return switch variable variables while
""".split())
_SHORT_TECHNOLOGIES = {"c", "go"}
_COMPARISON_WORDS = {"cual", "cuales", "diferencia", "diferencias", "diferencian"}
_PREVENTION_WORDS = {"prevencion", "previene", "prevenir"}
_EXCERPT_LIMIT = 360
_MAX_EXCERPTS = 2


def _read_catalog(path: Path) -> str:
    with path.open("rb") as source:
        data = source.read(_MAX_CATALOG_BYTES + 1)
    if len(data) > _MAX_CATALOG_BYTES:
        raise ValueError("El catálogo supera el límite de tamaño.")
    return data.decode("utf-8")


def _literal(catalog: str, name: str, opening: str, closing: str):
    pattern = rf"^const {name} = ({re.escape(opening)}.*?^{re.escape(closing)});"
    blocks = re.findall(pattern, catalog, flags=re.MULTILINE | re.DOTALL)
    if len(blocks) != 1:
        raise ValueError(f"Declaración de catálogo inválida: {name}")

    def as_json(match):
        if match["quoted"]:
            if match["quoted"].startswith('"'):
                return match["quoted"]
            return json.dumps(ast.literal_eval(match["quoted"]))
        return json.dumps(match["key"]) if match["key"] else ""

    # The slice is data only. Unsupported JavaScript expressions fail JSON parsing.
    return json.loads(_JS_DATA_TOKEN.sub(as_json, blocks[0]))


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(char for char in text if not unicodedata.combining(char))
    text = re.sub(r"\bc\+\+", "cplusplus", text)
    text = re.sub(r"\bc#", "csharp", text)
    text = " ".join(re.findall(r"[^\W_]+", text))
    text = re.sub(r"\bjava script\b", "javascript", text)
    return re.sub(r"\b(node|next) js\b", r"\1js", text)


def _contains(query: str, phrase: str) -> bool:
    return bool(phrase and f" {phrase} " in f" {query} ")


def _sources(card: dict) -> list[list[str]]:
    sources = []
    urls = set()
    for title, url in card.get("sources", []):
        if not title or not url or any(char.isspace() for char in url) or "\\" in url:
            continue
        try:
            parts = urlsplit(url)
            if parts.scheme != "https" or not parts.hostname or parts.username is not None:
                continue
            netloc = parts.netloc.lower()
            if parts.port == 443:
                netloc = netloc.removesuffix(":443")
            canonical = parts._replace(netloc=netloc).geturl()
        except ValueError:
            continue
        if canonical not in urls:
            urls.add(canonical)
            sources.append([title, canonical])
        if len(sources) == 3:
            break
    return sources


def _answer(card: dict) -> dict:
    return {
        "title": card["title"],
        "summary": card["summary"],
        "code": card.get("code", ""),
        "detail": card.get("detail", ""),
        "sources": _sources(card),
    }


def _keywords(text: str) -> frozenset[str]:
    return frozenset(
        word for word in _normalize(text).split()
        if len(word) >= 3 and word not in _QUESTION_WORDS
    )


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    prefix = text[:limit - 1]
    return (prefix.rsplit(" ", 1)[0] if " " in prefix else prefix) + "…"


@dataclass(frozen=True)
class _Document:
    card_id: str
    path: str
    topics: frozenset[str]
    title: str
    keywords: frozenset[str]
    answer: dict

    @classmethod
    def build(cls, card_id: str, path: str, topics: Iterable[str], data: dict) -> _Document:
        answer = _answer(data)
        keywords = _keywords(" ".join(answer[key] for key in ("title", "summary", "detail")))
        return cls(card_id, path, frozenset(topics), _normalize(answer["title"]), keywords, answer)

    def excerpt(self, sources: list[list[str]], version: str) -> dict:
        summary = _clip(" ".join((self.answer["summary"], self.answer["detail"])), _EXCERPT_LIMIT)
        return {
            "title": _clip(self.answer["title"], 160),
            "summary": summary,
            "sources": sources,
            "cardId": self.card_id,
            "catalogVersion": version,
            "document": self.path,
            "technologies": sorted(self.topics),
        }


class Retriever:
    def __init__(self, root: Path):
        library = _read_catalog(root / "js" / "library.js")
        topics = _read_catalog(root / "js" / "topics.js")
        aliases = _literal(library, "aliases", "{", "}")
        technology_cards = _literal(topics, "technologyCards", "[", "]")
        concept_cards = _literal(library, "conceptCards", "[", "]")
        canonical = json.dumps([aliases, technology_cards, concept_cards], sort_keys=True, ensure_ascii=False)
        self.catalog_version = "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        self._topics = {
            card["id"]: (
                tuple(_normalize(name) for name in [card["title"], *aliases.get(card["id"], [])]),
                _Document.build(f'technology:{card["id"]}', "js/topics.js", (card["id"],), card),
            )
            for card in technology_cards
        }
        self._concepts = [
            (
                card.get("needsAllTopics", False),
                tuple(_normalize(term) for term in card["terms"]),
                _Document.build(
                    "concept:" + _normalize(card["title"]).replace(" ", "-"),
                    "js/library.js", card["topics"], card,
                ),
            )
            for card in concept_cards
        ]
        documents = [doc for _, _, doc in self._concepts] + [doc for _, doc in self._topics.values()]
        self._frequencies = Counter(word for document in documents for word in document.keywords)

    def _find(self, question: str) -> tuple[_Document | None, list[tuple[float, _Document]], set[str]]:
        # Distinguish the Map object from the Array.map method.
        query = _normalize(re.sub(r"(?<![.\w])Map\b", "Map objeto", question))
        explicit_short = {match.lower() for match in re.findall(r"(?<![\w+#])(?:C|Go)(?![\w+#])", question)}
        words = frozenset(query.split()) - _QUESTION_WORDS
        topic_matches = {
            topic: phrases
            for topic, (names, _) in self._topics.items()
            if (phrases := tuple(
                name for name in names
                if _contains(query, name)
                and (topic not in _SHORT_TECHNOLOGIES or words == {name} or " " in name or topic in explicit_short)
            ))
        }
        ids = set(topic_matches)
        candidates = []
        complete = []
        for needs_all, terms, document in self._concepts:
            topics, title = document.topics, document.title
            if not document.answer["sources"]:
                continue
            if needs_all and not topics <= ids:
                continue
            if ids and not topics & ids:
                continue
            hits = [term for term in terms if _contains(query, term)]
            title_hit = _contains(query, title)
            score = max((len(hit.split()) for hit in hits), default=0) + 3 * title_hit
            lexical = (words & document.keywords) - _GENERIC_TERMS
            if hits or title_hit or (ids and len(lexical) >= 2):
                contextual_score = 3 * score + len(topics & ids) + sum(
                    1 / self._frequencies[word] for word in sorted(lexical)
                )
                candidates.append((contextual_score, document))
            if not (hits or title_hit):
                continue
            supported = [
                *hits,
                *(phrase for topic in topics & ids for phrase in topic_matches[topic]),
            ]
            if title_hit:
                supported.append(title)
            covered = set(" ".join(supported).split())
            if needs_all:
                covered.update(_COMPARISON_WORDS)
            if title.startswith("prevencion de "):
                covered.update(_PREVENTION_WORDS)
            if words <= covered and (ids or title_hit or set(hits) - _GENERIC_TERMS):
                complete.append((score, document))

        for topic, (_, document) in self._topics.items():
            if topic in ids and document.answer["sources"]:
                candidates.append((0, document))
                if any(words == set(name.split()) - _QUESTION_WORDS for name in topic_matches[topic]):
                    complete.append((0, document))

        complete.sort(key=lambda item: item[0], reverse=True)
        covered = bool(complete and (len(complete) == 1 or complete[0][0] > complete[1][0]))
        return complete[0][1] if covered else None, candidates, ids

    def match(self, question: str) -> dict | None:
        """Return a sourced card only when the request is sufficiently covered."""
        document, _, _ = self._find(question)
        return deepcopy(document.answer) if document else None

    def context(self, question: str) -> list[dict]:
        """Return at most two short related excerpts when no card covers the request."""
        return self.retrieve(question)[1]

    def retrieve(self, question: str, *, include_covered: bool = False) -> tuple[dict | None, list[dict]]:
        """Return the direct answer and the bounded context from one ranking pass."""
        direct, matches, ids = self._find(question)
        answer = deepcopy(direct.answer) if direct else None
        if answer and not include_covered:
            return answer, []

        seen = set()
        excerpts = []
        remaining_topics = ids.copy()
        while matches and len(excerpts) < _MAX_EXCERPTS:
            if direct:
                document = direct
                matches = [item for item in matches if item[1] is not direct]
                direct = None
            else:
                # Once a topic is represented, favor another queried technology
                # before retrieving multiple excerpts for the same subject.
                matches.sort(key=lambda item: (
                    len(item[1].topics & remaining_topics), item[0],
                ), reverse=True)
                _, document = matches.pop(0)
            sources = []
            for title, url in document.answer["sources"]:
                if url not in seen:
                    sources.append([title, url])
                    seen.add(url)
            if sources:
                excerpts.append(document.excerpt(sources, self.catalog_version))
                remaining_topics.difference_update(document.topics)
        return answer, excerpts
