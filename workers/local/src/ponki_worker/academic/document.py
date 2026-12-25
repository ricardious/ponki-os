"""Validated document blocks for manual PDF drafts, independent of presentation."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

NUMBERED = re.compile(r"\d+(?:\.\d+)*[.)]?\s")  # "2 Title", "2. Title", "2.1 Title"

Text = Annotated[str, StringConstraints(min_length=1, max_length=50000, pattern=r"\S")]


class Prose(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["heading", "paragraph", "code", "equation", "quote", "diagram"]
    text: Text


class Table(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["table"]
    rows: list[list[str]] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def rectangular(self) -> "Table":
        width = len(self.rows[0])
        if not 1 <= width <= 8 or any(len(row) != width for row in self.rows):
            raise ValueError("expected rectangular table")
        return self


class Items(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["list", "steps"]
    items: list[Text] = Field(min_length=1, max_length=100)


Block = Annotated[Prose | Table | Items, Field(discriminator="kind")]
Document = Annotated[list[Block], Field(min_length=1, max_length=300)]


def plain_document(blocks: Document) -> str:
    parts = []
    for block in blocks:
        if isinstance(block, Table):
            parts.extend(" | ".join(row) for row in block.rows)
        elif isinstance(block, Items):
            parts.extend(
                f"{i}. {item}" if block.kind == "steps" else f"• {item}"
                for i, item in enumerate(block.items, 1)
            )
        else:
            parts.append(block.text)
    return "\n\n".join(parts)


def typeset(blocks: Document, *, numbered: bool, article: bool) -> list[dict]:
    """Map to the same safe Typst input as older Markdown drafts."""

    def literal(value: str) -> dict:
        return {"kind": "text", "value": value}

    # Never mix our numbers with the ones the author already wrote.
    numbered = numbered and not any(
        isinstance(b, Prose) and b.kind == "heading" and NUMBERED.match(b.text) for b in blocks
    )
    output = []
    section = 0
    for block in blocks:
        if isinstance(block, Table):
            output.append(
                {"kind": "table", "value": [[literal(cell) for cell in row] for row in block.rows]}
            )
        elif isinstance(block, Items):
            output.append(
                {
                    "kind": "ordered_list" if block.kind == "steps" else "bullet_list",
                    "start": 1,
                    "value": [literal(item) for item in block.items],
                }
            )
        elif block.kind == "code":
            output.append({"kind": "code_block", "value": block.text})
        elif block.kind == "diagram":
            output.append({"kind": "diagram", "value": block.text})
        else:
            text = block.text
            if (
                block.kind == "heading"
                and numbered
                and not (article and text.casefold() == "resumen")
            ):
                section += 1
                text = f"{section}. {text}"
            output.append(
                {
                    "kind": "blockquote" if block.kind == "quote" else block.kind,
                    "value": [literal(text)],
                }
            )
    return output
