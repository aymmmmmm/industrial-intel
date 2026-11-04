from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Category = Literal["analytics", "platform", "timeseries", "phm", "agent", "application"]
Nature = Literal["vendor", "paper", "preprint", "abstract", "independent"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", serialize_by_alias=True)


class LoginInput(StrictModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class ImportInput(StrictModel):
    url: str = Field(min_length=8, max_length=2048)
    request_key: str = Field(min_length=8, max_length=80)


class EvidenceInput(StrictModel):
    document_version_id: str
    block_id: str
    quote: str = Field(min_length=1, max_length=10000)
    claim: str = Field(min_length=1, max_length=4000)
    nature: Nature
    conditions: str = Field(default="", max_length=4000)

    @field_validator("quote", "claim")
    @classmethod
    def evidence_not_blank(cls, value):
        if not value.strip():
            raise ValueError("证据摘录和事实不能为空")
        return value


class Block(StrictModel):
    type: Literal["paragraph", "list", "table"] = "paragraph"
    text: str = Field(default="", max_length=12000)
    items: list[str] = Field(default_factory=list, max_length=40)
    headers: list[str] = Field(default_factory=list, max_length=12)
    rows: list[list[str]] = Field(default_factory=list, max_length=80)
    evidence_ids: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def valid_table(self):
        if self.type == "table" and (not self.headers or any(len(r) != len(self.headers) for r in self.rows)):
            raise ValueError("表格必须有表头，且每行列数必须一致")
        return self


class DiagramNode(StrictModel):
    id: str = Field(pattern=r"^n[1-9][0-9]?$")
    label: str = Field(min_length=1, max_length=28)
    evidence_ids: list[str] = Field(min_length=1, max_length=10)


class DiagramEdge(StrictModel):
    from_: str = Field(alias="from")
    to: str
    label: str = Field(min_length=1, max_length=24)
    basis: Literal["reported", "inference"]
    evidence_ids: list[str] = Field(min_length=1, max_length=10)


class Diagram(StrictModel):
    kind: Literal["flow", "logic"]
    title: str = Field(min_length=1, max_length=60)
    caption: str = Field(min_length=1, max_length=400)
    alt: str = Field(min_length=1, max_length=600)
    nodes: list[DiagramNode] = Field(min_length=3, max_length=6)
    edges: list[DiagramEdge] = Field(min_length=2, max_length=7)

    @model_validator(mode="after")
    def valid_graph(self):
        from .diagrams import validate_graph

        validate_graph(self.model_dump(by_alias=True))
        return self


class Section(StrictModel):
    diagram: Diagram | None = None
    lead: str = Field(default="", max_length=1500)
    blocks: list[Block] = Field(default_factory=list, max_length=80)


class Summary(StrictModel):
    reading: str = Field(default="", max_length=600)
    insight: str = Field(default="", max_length=600)


class ArticleContent(StrictModel):
    title: str = Field(min_length=1, max_length=300)
    category: Category
    publisher: str = Field(default="", max_length=250)
    source_date: date | None = None
    basis: str = Field(default="", max_length=250)
    summary: Summary = Field(default_factory=Summary)
    reading: Section = Field(default_factory=Section)
    insight: Section = Field(default_factory=Section)

    @model_validator(mode="after")
    def one_diagram(self):
        if self.reading.diagram and self.insight.diagram:
            raise ValueError("每篇文章最多一张图解")
        return self

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, value):
        if not value.strip():
            raise ValueError("标题不能为空")
        return value.strip()


class ArticleCreate(StrictModel):
    event_key: str = Field(min_length=3, max_length=500)
    content: ArticleContent

    @field_validator("event_key")
    @classmethod
    def event_identifier(cls, value):
        value = value.strip()
        if len(value) < 3:
            raise ValueError("事件标识至少包含三个非空字符")
        if value.startswith(("http://", "https://")):
            from .extraction import canonical_url

            from .paper_source import paper_identity

            value = paper_identity(canonical_url(value))
        if value.lower().startswith("https://doi.org/"):
            value = "doi:" + value[16:].lower()
        elif value.lower().startswith("doi:"):
            value = value.lower()
        return value


class ArticleEdit(StrictModel):
    expected_revision: int = Field(ge=1)
    content: ArticleContent


class RevisionInput(StrictModel):
    expected_revision: int = Field(ge=1)


class PublishInput(RevisionInput):
    evidence_reviewed: bool


class MemberEdit(StrictModel):
    active: bool


class MemberCreate(StrictModel):
    username: str = Field(min_length=3, max_length=80, pattern=r"^[a-zA-Z0-9_.-]+$")
    display_name: str = Field(min_length=1, max_length=100)

    @field_validator("display_name")
    @classmethod
    def display_not_blank(cls, value):
        if not value.strip():
            raise ValueError("显示名不能为空")
        return value.strip()


class PasswordChange(StrictModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=12, max_length=256)

    @field_validator("new_password")
    @classmethod
    def password_not_blank(cls, value):
        if not value.strip():
            raise ValueError("新密码不能全部为空格")
        return value
