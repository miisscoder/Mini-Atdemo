import uuid
from datetime import datetime
from sqlalchemy import String, Text, DateTime, ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship
from .db import Base
class Project(Base):
    __tablename__="projects"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    name: Mapped[str]=mapped_column(String(200), default="Untitled App")
    prompt: Mapped[str]=mapped_column(Text, default="")
    analysis: Mapped[str]=mapped_column(Text, default="")
    plan: Mapped[str]=mapped_column(Text, default="")
    current_version_id: Mapped[str|None]=mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime]=mapped_column(DateTime, default=datetime.utcnow)
    conversations=relationship("Conversation", back_populates="project", order_by="Conversation.created_at")
    versions=relationship("CodeVersion", back_populates="project", order_by="CodeVersion.number")
class Conversation(Base):
    __tablename__="conversations"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    project_id: Mapped[str]=mapped_column(ForeignKey("projects.id"))
    role: Mapped[str]=mapped_column(String(20)); content: Mapped[str]=mapped_column(Text)
    created_at: Mapped[datetime]=mapped_column(DateTime, default=datetime.utcnow)
    project=relationship("Project", back_populates="conversations")
class CodeVersion(Base):
    __tablename__="code_versions"
    id: Mapped[str]=mapped_column(String(36), primary_key=True, default=lambda:str(uuid.uuid4()))
    project_id: Mapped[str]=mapped_column(ForeignKey("projects.id"))
    number: Mapped[int]=mapped_column(Integer); html: Mapped[str]=mapped_column(Text)
    created_at: Mapped[datetime]=mapped_column(DateTime, default=datetime.utcnow)
    project=relationship("Project", back_populates="versions")
