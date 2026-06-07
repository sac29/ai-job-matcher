import re
import io
import os
import tempfile
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from docx import Document
import textract

# Simple keyword list to heuristically recognise a resume document
RESUME_KEYWORDS = [
    "experience",
    "education",
    "skills",
    "professional summary",
    "work history",
    "objective",
    "projects",
    "certifications",
]

def is_likely_resume(text: str) -> bool:
    """Return True if the extracted PDF text contains typical resume keywords and is of reasonable length.
    This is a lightweight heuristic, not a guarantee of correctness.
    """
    lowered = text.lower()
    # Require at least one common resume keyword and a minimum word count to avoid short non‑resume PDFs.
    return any(keyword in lowered for keyword in RESUME_KEYWORDS) and len(text.split()) > 100

def extract_resume_skills(text: str) -> set[str]:
    """Naively extract candidate skill tokens from the resume text.
    For now we split on non‑alphanumeric characters and lower‑case the tokens.
    Advanced NLP can replace this later.
    """
    tokens = set(re.findall(r"[A-Za-z0-9\+\#]+", text.lower()))
    return tokens

# Helper to extract text from PDF
def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Extracts text content from PDF binary data."""
    try:
        pdf_file = io.BytesIO(pdf_bytes)
        reader = PdfReader(pdf_file)
        text = ""
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"
        return text.strip()
    except Exception as e:
        logger.error(f"Error parsing PDF resume: {e}")
        raise ValueError(f"Failed to parse PDF resume: {str(e)}")

# Helper to extract text from DOCX using python-docx
def extract_text_from_docx(docx_bytes: bytes) -> str:
    """Extract text from a DOCX file using python-docx."""
    try:
        with io.BytesIO(docx_bytes) as f:
            document = Document(f)
            return "\n".join([para.text for para in document.paragraphs if para.text])
    except Exception as e:
        logger.error(f"Error parsing DOCX resume: {e}")
        raise ValueError(f"Failed to parse DOCX resume: {str(e)}")

# Generic extraction using textract for other formats
def extract_text_generic(file_bytes: bytes) -> str:
    """Extract text from various document formats using textract."""
    try:
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            tmp.write(file_bytes)
            tmp_path = tmp.name
        text = textract.process(tmp_path).decode('utf-8')
        os.remove(tmp_path)
        return text.strip()
    except Exception as e:
        logger.error(f"Error parsing document: {e}")
        raise ValueError(f"Failed to parse document: {str(e)}")

# Unified extractor based on filename extension
def extract_text_from_file(file_bytes: bytes, filename: str) -> str:
    """Dispatch to appropriate extractor based on file extension."""
    ext = os.path.splitext(filename.lower())[1]
    if ext == ".pdf":
        return extract_text_from_pdf(file_bytes)
    elif ext == ".docx":
        return extract_text_from_docx(file_bytes)
    else:
        # fallback to generic textract for other doc types (doc, txt, etc.)
        return extract_text_generic(file_bytes)

import tempfile
from docx import Document
import textract
# Simple keyword list to heuristically recognise a resume document
RESUME_KEYWORDS = [
    "experience",
    "education",
    "skills",
    "professional summary",
    "work history",
    "objective",
    "projects",
    "certifications",
]

def is_likely_resume(text: str) -> bool:
    """Return True if the extracted PDF text contains typical resume keywords and is of reasonable length.
    This is a lightweight heuristic, not a guarantee of correctness.
    """
    lowered = text.lower()
    # Require at least one common resume keyword and a minimum word count to avoid short non‑resume PDFs.
    return any(keyword in lowered for keyword in RESUME_KEYWORDS) and len(text.split()) > 100

def extract_resume_skills(text: str) -> set[str]:
    """Naively extract candidate skill tokens from the resume text.
    For now we split on non‑alphanumeric characters and lower‑case the tokens.
    Advanced NLP can replace this later.
    """
    tokens = set(re.findall(r"[A-Za-z0-9\+\#]+", text.lower()))
    return tokens

async def get_all_job_skills(db: AsyncSession) -> set[str]:
    """Collect the union of all skill strings from every Job record.
    Returns a set of lower‑cased skill names.
    """
    stmt = select(Job.skills_required)
    result = await db.execute(stmt)
    all_skills: set[str] = set()
    for skill_list in result.scalars():
        for skill in skill_list:
            all_skills.add(skill.lower())
    return all_skills

import logging
from typing import List, Tuple, Optional
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from pydantic import BaseModel, Field

from langchain_groq import ChatGroq
from langchain_core.prompts import ChatPromptTemplate
from backend.models import Job
from backend.embeddings import get_embedding
from backend.config import settings

logger = logging.getLogger(__name__)

# Pydantic schema for structured output from the LLM


class JobMatchEvaluation(BaseModel):
    match_score: int = Field(
        ...,
        description="Suitability score between 0 and 100 based on alignment of candidate's skills and experience with job requirements.",
        ge=0,
        le=100
    )
    reasoning: str = Field(
        ...,
        description="A concise 2 to 3 line explanation of why this job fits the candidate's profile, highlighting key alignments."
    )
    highlighted_bullet: str = Field(
        ...,
        description="One specific accomplishment or bullet point from the candidate's resume that is highly relevant to this job and should be highlighted in their cover letter."
    )


def extract_text_from_pdf(pdf_bytes: bytes) -> str:
    """Extracts text content from PDF binary data."""
    try:
        pdf_file = io.BytesIO(pdf_bytes)
        reader = PdfReader(pdf_file)
        text = ""
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text += page_text + "\n"
        return text.strip()
    except Exception as e:
        logger.error(f"Error parsing PDF resume: {e}")
        raise ValueError(f"Failed to parse PDF resume: {str(e)}")


async def get_top_vector_matches(
    db: AsyncSession,
    resume_embedding: List[float],
    limit: int = 5
) -> List[Tuple[Job, float]]:
    """
    Performs cosine similarity search using pgvector in PostgreSQL.
    Returns a list of tuples: (Job, similarity_score).
    """
    try:
        # pgvector cosine_distance returns values from 0 (identical) to 2 (opposite)
        # Cosine similarity = 1 - cosine_distance
        stmt = select(
            Job,
            (1.0 - Job.embedding.cosine_distance(resume_embedding)).label("similarity")
        ).order_by(
            Job.embedding.cosine_distance(resume_embedding)
        ).limit(limit)

        result = await db.execute(stmt)
        return [(row[0], float(row[1])) for row in result.all()]
    except Exception as e:
        logger.error(f"Error executing vector search: {e}")
        raise


async def evaluate_job_match(
    resume_text: str,
    job: Job,
    similarity_score: float
) -> JobMatchEvaluation:
    """
    Evaluates a candidate's resume against a specific job using ChatGroq.
    Enforces structured output matching the JobMatchEvaluation schema.
    Includes a robust fallback if LLM service is offline or rate-limited.
    """
    if not settings.GROQ_API_KEY:
        logger.warning(
            "GROQ_API_KEY is not configured. Falling back to heuristic matching."
        )
        # Extract candidate skills for more customized fallback reasoning
        candidate_skills = extract_resume_skills(resume_text)
        return get_fallback_evaluation(job, similarity_score, candidate_skills)

    # Compute candidate skills once for potential use in LLM prompt or fallback
    candidate_skills = extract_resume_skills(resume_text)
    try:
        # Initialize ChatGroq LLM
        llm = ChatGroq(
            groq_api_key=settings.GROQ_API_KEY,
            model_name=settings.GROQ_MODEL,
            temperature=0.1
        )

        # Enforce structured output via Pydantic
        structured_llm = llm.with_structured_output(JobMatchEvaluation)

        # Prepare evaluation prompts, now including candidate skills for richer context
        eval_prompt = ChatPromptTemplate.from_messages([
            ("system", (
                "You are an expert technical recruiter matching candidates to job opportunities.\n"
                "Analyze the provided resume, the candidate's listed skills, and the job description carefully.\n"
                "Compare candidate's experience, technical skills, and background against the job description.\n"
                "Generate a suitability score between 0 and 100, a concise 2-to-3 line reasoning, "
                "and select/summarize one specific bullet point from the candidate's resume that should be highlighted in a cover letter."
            )),
            ("user", (
                "CANDIDATE RESUME:\n"
                "------------------\n"
                "{resume_text}\n"
                "------------------\n\n"
                "CANDIDATE SKILLS: {candidate_skills}\n"
                "------------------\n\n"
                "JOB DESCRIPTION:\n"
                "------------------\n"
                "Title: {job_title}\n"
                "Company: {job_company}\n"
                "Required Skills: {job_skills}\n"
                "Description: {job_description}\n"
                "------------------\n"
            ))
        ])

        chain = eval_prompt | structured_llm

        # Async invoke ChatGroq
        evaluation = await chain.ainvoke({
            "resume_text": resume_text,
            "candidate_skills": ", ".join(sorted(candidate_skills)),
            "job_title": job.title,
            "job_company": job.company,
            "job_skills": ", ".join(job.skills_required),
            "job_description": job.description
        })

        return evaluation

    except Exception as e:
        logger.error(
            f"LLM match evaluation failed for job {job.id}: {e}", exc_info=True)
        # Sentry will catch the logged exception in production. Return fallback.
        return get_fallback_evaluation(job, similarity_score, candidate_skills)


def get_fallback_evaluation(job: Job, similarity_score: float, candidate_skills: set[str]) -> JobMatchEvaluation:
    """Generates a tailored heuristic matching response when the LLM is unavailable.
    Uses overlap between job required skills and candidate skills for customized reasoning.
    """
    # Scale cosine similarity (usually 0.3 - 0.8 for unrelated to closely-aligned) to 0 - 100 range
    score = int(min(max((similarity_score - 0.2) * 1.5 * 100, 10.0), 98.0))

    # Determine overlapping skills and description overlap
    overlapping = candidate_skills.intersection(set(s.lower() for s in job.skills_required))
    overlap_list = list(overlapping)[:3]
    # Extract words from job description for overlap
    description_words = set(re.findall(r"[A-Za-z0-9+#]+", job.description.lower()))
    description_overlap = candidate_skills.intersection(description_words)
    description_overlap_list = list(description_overlap)[:3]
    if overlap_list:
        overlap_str = ", ".join(overlap_list)
        reasoning = (
            f"This job matches your profile with a {score}% similarity score. "
            f"Key overlapping skills: {overlap_str}. "
            f"The role also aligns with your experience in {', '.join(job.skills_required[:2])}."
        )
        # Add description overlap if available
        if description_overlap_list:
            reasoning += f" Notable relevant points from the job description include: {', '.join(description_overlap_list)}."
        highlighted_bullet = f"Demonstrated expertise in {overlap_str} which is directly relevant to this position."
    else:
        # Fallback generic reasoning when no skill overlap
        reasoning = (
            f"This job matches your profile with a {score}% similarity score based on overall semantic similarity. "
            f"Relevant job skills include {', '.join(job.skills_required[:3])}."
        )
        if description_overlap_list:
            reasoning += f" Notable relevant points from the job description include: {', '.join(description_overlap_list)}."
        highlighted_bullet = (
            f"Showcase your experience with {', '.join(job.skills_required[:2])} as highlighted in your resume."
        )

    return JobMatchEvaluation(
        match_score=score,
        reasoning=reasoning,
        highlighted_bullet=highlighted_bullet
    )
