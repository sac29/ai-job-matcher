# Arya: Smart Job Matcher

Arya is an AI-powered job matching agent that helps candidates instantly identify the most relevant opportunities from a batch of job descriptions. Given a resume (PDF or text upload), Arya parses the content, performs a fast vector similarity search using `pgvector` in PostgreSQL, evaluates the top candidates with **ChatGroq** (via **LangChain**) in real-time, and streams the results progressively to a modern React dashboard.

---

## Architecture & Design Decisions

This project is built as a production-grade system prioritizing efficiency, low latency, and reliability. 

```
                                      +------------------------------------+
                                      |     React + TypeScript Frontend    |
                                      +-----------------+------------------+
                                                        |
                                                        | POST /api/match (SSE Stream)
                                                        v
                                      +------------------------------------+
                                      |           FastAPI Backend          |
                                      +--------+-----------------+---------+
                                               |                 |
                         Check Exact &         |                 | Check Semantic
                       Granular Matches        v                 v Cache (>96% Similarity)
                       +-------------------------+     +-------------------------+
                       |   Redis Key-Value DB    |     | PostgreSQL + pgvector   |
                       +-------------------------+     +-------------------------+
                                                                 |
                                                                 | Compute Embedding &
                                                                 | Query Top 5 JDs
                                                                 v
                                                       +-------------------------+
                                                       | LangChain + ChatGroq   |
                                                       | (Structured Llama 3)    |
                                                       +-------------------------+
```

### 1. Vector Retrieval (`pgvector` in PostgreSQL)
- **Why pgvector?** Instead of spinning up a heavy external vector database (like Qdrant or Milvus), we leverage `pgvector` inside our primary PostgreSQL instance. This keeps the database architecture clean, reduces network hops, and allows us to perform vector similarity queries alongside standard relational queries in a single database transaction.
- **Embedding Model**: We use the HuggingFace `all-MiniLM-L6-v2` model (384 dimensions) running **100% locally** via the `sentence-transformers` library.
  - *Tradeoff Justification*: Local embeddings are completely free, require zero network latency, and avoid external API dependency. Since the model is lightweight (120MB), we pre-cache it inside the Docker image during the build phase. This eliminates cold-start latency when the container first boots.

### 2. Multi-Layer Caching (Redis & pgvector)
To avoid redundant LLM calls (which are slow and cost-prohibitive), we implement three layers of caching:
1. **Exact Cache (Redis)**: When a resume is submitted, we calculate its SHA-256 hash. If we find the exact hash key in Redis (`match:results:<resume_hash>`), we return the top 5 matches instantly.
2. **Semantic Cache (pgvector + DB)**: If a candidate updates a single word, standard hashing fails. To solve this, before running vector queries or LLM calls, we query the `resumes` table using `pgvector` cosine similarity. If we find a previously processed resume with **>96% similarity**, we load its matches, link them to the new resume hash, cache them in Redis, and return them. This completely bypasses the LLM for similar uploads.
3. **Granular Evaluation Cache (Redis)**: We cache individual evaluations at the `match:eval:<resume_hash>:<job_id>` level. During a cold run, if a resume has partial evaluations cached, we fetch them from Redis and only query ChatGroq for the missing evaluations.

### 3. LLM Orchestration & Structured Output (LangChain + ChatGroq)
- **Why ChatGroq?** Groq provides ultra-fast, sub-second inference speeds. We use `openai/gpt-oss-120b` (configured via `.env`) which has excellent reasoning and formatting compliance.
- **Structured Outputs**: We use LangChain's `with_structured_output` bound to a strict Pydantic model (`JobMatchEvaluation`). This leverages tool calling under the hood to ensure the model outputs a valid, typed JSON object containing:
  - `match_score` (0-100)
  - `reasoning` (2-3 lines explaining the fit)
  - `highlighted_bullet` (a key accomplishment/bullet from the resume to highlight in a cover letter)
- **Graceful Fallback**: If the Groq API fails (rate limits or invalid API key), the system captures the event (logged to Sentry) and falls back to a vector-similarity heuristic score and generic match summary, ensuring the app never crashes.

### 4. Streaming Protocol (Server-Sent Events)
Instead of a single blocking request, we stream responses chunk-by-chunk using a `StreamingResponse` from FastAPI.
- The stream reports startup progress (e.g. "Extracting PDF...", "Querying vector database...") and then emits `match` events for the top 5 jobs one-by-one as the LLM finishes evaluations.
- This creates a highly responsive UX: the user gets instant status logs within 500ms, and cards appear on the dashboard progressively rather than waiting for a full 15-second block.

### 5. Observability (Sentry)
- Sentry is configured to catch exceptions automatically in FastAPI.
- A custom performance transaction (`match_resume`) is captured, logging resume hashes and tracking latency metrics to monitor performance and spot LLM bottleneck areas.

---

## Setup Instructions

Make sure you have **Docker** and **Docker Compose** installed and running on your system.

### 1. Configure Environment Variables
Copy the sample environment file to create a `.env` file:
```bash
cp .env.example .env
```
Open `.env` and configure your API keys:
```env
# Add your ChatGroq API Key (required for LLM matching)
GROQ_API_KEY=gsk_...

# Sentry DSN (optional, for tracking performance/errors)
SENTRY_DSN=
```

### 2. Start the Application
Run the following command in the project root directory:
```bash
docker-compose up --build
```
This command builds the frontend and backend services, starts PostgreSQL with pgvector, launches Redis, and mounts healthchecks to wait for DB/Redis initialization before starting the backend.

### 3. Access the Services
Once started, the services will be available at:
- **React Frontend**: [http://localhost:5173](http://localhost:5173)
- **FastAPI Backend**: [http://localhost:8000](http://localhost:8000)
- **API Health Check**: [http://localhost:8000/api/health](http://localhost:8000/api/health)

---

## Future Enhancements & What I'd Do Differently with 1 More Week

If given another week, I would implement:
1. **Background Worker Queue (Celery/RQ)**: Currently, the streaming is handled synchronously within the FastAPI request thread. For higher concurrency, I would move resume parsing and LLM calls to Celery workers using Redis as a broker, and stream updates over WebSockets connected to a pub/sub topic.
2. **Advanced Semantic Parser**: Use an LLM to parse raw resumes into structured JSON profiles (skills, experience, projects) before generating embeddings. This filters out noise (like addresses or references) and produces much more accurate embeddings than raw text representations.
3. **Optimized Vector Indexing**: Create an HNSW index on the job embeddings column in PostgreSQL to speed up vector lookup times once the job list grows to thousands.
4. **Interactive Cover Letter Generator**: Enable the candidate to click a job card and generate a fully customized cover letter in real-time, leveraging the matched reasoning and highlighted bullet points already cached in the database.

---

## Known Limitations
- **PDF Extraction**: Complex multi-column PDF layouts might have text extracted out-of-order by `pypdf`. A layout-aware extractor (like `pdfplumber` or OCR-based extraction) would be needed for a production resume parser.
- **LLM Rate Limits**: Groq's free tier has tight Rate Limits (RPM/TPM). Multiple concurrent uploads will trigger rate limits, which are handled by our heuristic fallback mechanism.
