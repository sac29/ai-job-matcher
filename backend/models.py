from sqlalchemy import Column, String, Integer, Text, JSON, DateTime, func
from pgvector.sqlalchemy import Vector
from backend.database import Base


class Job(Base):
    __tablename__ = "jobs"

    id = Column(String, primary_key=True, index=True)
    title = Column(String, nullable=False)
    company = Column(String, nullable=False)
    location = Column(String, nullable=False)
    remote = Column(String, nullable=False)
    experience_min_years = Column(Integer, nullable=True)
    experience_max_years = Column(Integer, nullable=True)
    salary_range = Column(String, nullable=True)
    posted_date = Column(String, nullable=True)
    skills_required = Column(JSON, nullable=False, default=list)
    description = Column(Text, nullable=False)
    apply_url = Column(String, nullable=True)

    # 384 dimensions matching all-MiniLM-L6-v2
    embedding = Column(Vector(384), nullable=True)


class Resume(Base):
    __tablename__ = "resumes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    resume_hash = Column(String, unique=True, index=True, nullable=False)
    parsed_text = Column(Text, nullable=False)
    embedding = Column(Vector(384), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class JobMatch(Base):
    __tablename__ = "job_matches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    resume_hash = Column(String, index=True, nullable=False)
    job_id = Column(String, index=True, nullable=False)
    match_score = Column(Integer, nullable=False)
    reasoning = Column(Text, nullable=False)
    highlighted_bullet = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
