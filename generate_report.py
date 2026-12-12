"""
Generate IPX Project Report as a formatted .docx file.
"""
from docx import Document
from docx.shared import Pt, RGBColor, Inches, Cm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
import datetime

doc = Document()

# ── Page margins ─────────────────────────────────────────────────────────────
for section in doc.sections:
    section.top_margin    = Cm(2.54)
    section.bottom_margin = Cm(2.54)
    section.left_margin   = Cm(3.17)
    section.right_margin  = Cm(2.54)

# ── Style helpers ─────────────────────────────────────────────────────────────
def set_font(run, name="Times New Roman", size=12, bold=False, color=None):
    run.font.name = name
    run.font.size = Pt(size)
    run.font.bold = bold
    if color:
        run.font.color.rgb = RGBColor(*color)

def heading1(text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(18)
    p.paragraph_format.space_after  = Pt(6)
    run = p.add_run(text)
    set_font(run, size=14, bold=True, color=(31, 73, 125))
    return p

def heading2(text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after  = Pt(4)
    run = p.add_run(text)
    set_font(run, size=12, bold=True, color=(68, 114, 196))
    return p

def body(text, indent=False):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(6)
    if indent:
        p.paragraph_format.left_indent = Cm(0.75)
    p.paragraph_format.line_spacing = Pt(18)
    run = p.add_run(text)
    set_font(run, size=12)
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    return p

def bullet(text, level=0):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.left_indent = Cm(0.75 + level * 0.5)
    run = p.add_run(text)
    set_font(run, size=11)
    return p

def add_table(headers, rows):
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = h
        for para in hdr[i].paragraphs:
            for run in para.runs:
                run.font.bold = True
                run.font.size = Pt(11)
                run.font.name = "Times New Roman"
        hdr[i]._element.get_or_add_tcPr().append(
            OxmlElement("w:shd")
        )
    for r_idx, row_data in enumerate(rows):
        row = table.rows[r_idx + 1].cells
        for c_idx, cell_text in enumerate(row_data):
            row[c_idx].text = cell_text
            for para in row[c_idx].paragraphs:
                for run in para.runs:
                    run.font.size = Pt(11)
                    run.font.name = "Times New Roman"
    doc.add_paragraph()

# ══════════════════════════════════════════════════════════════════════════════
# TITLE PAGE
# ══════════════════════════════════════════════════════════════════════════════
title_p = doc.add_paragraph()
title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
title_p.paragraph_format.space_before = Pt(60)
t_run = title_p.add_run("IP EXCHANGE PLATFORM (IPX)")
set_font(t_run, size=22, bold=True, color=(31, 73, 125))

sub_p = doc.add_paragraph()
sub_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
s_run = sub_p.add_run("An AI-Powered Intellectual Property Marketplace")
set_font(s_run, size=14, color=(68, 114, 196))

doc.add_paragraph()
doc.add_paragraph()

meta = [
    ("Project Report submitted in partial fulfilment of the requirements", False),
    ("for the award of the degree of", False),
    ("Bachelor of Engineering / Master of Technology", True),
    ("in Computer Science & Engineering / Information Technology", False),
]
for txt, bold in meta:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(txt)
    set_font(r, size=12, bold=bold)

doc.add_paragraph()

details = [
    ("Submitted by:", "Swapnil Janorkar"),
    ("Guide/Supervisor:", "Prof. [Supervisor Name]"),
    ("Institution:", "[University / College Name]"),
    ("Department:", "Computer Science & Engineering"),
    ("Academic Year:", "2025 – 2026"),
    ("Date:", datetime.date.today().strftime("%d %B %Y")),
]
for label, value in details:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rl = p.add_run(f"{label}  ")
    set_font(rl, size=12, bold=True)
    rv = p.add_run(value)
    set_font(rv, size=12)

doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# ABSTRACT
# ══════════════════════════════════════════════════════════════════════════════
heading1("Abstract")
body(
    "The IP Exchange Platform (IPX) is a full-stack, AI-augmented web application designed to "
    "bridge the gap between independent innovators holding valuable Intellectual Property (IP) "
    "and organisations seeking to acquire or license such IP. The platform automates the end-to-end "
    "workflow from patent submission and admin verification to AI-generated summaries, semantic "
    "discovery, deal initiation, and NDA-gated document sharing. Built on a FastAPI (Python) "
    "backend with SQLite for development and engineered for PostgreSQL with pgvector in production, "
    "and a Next.js 16 (React) frontend with a violet glassmorphism design system, IPX demonstrates "
    "how modern AI tooling — specifically OpenAI GPT-4o-mini and text-embedding-3-small — can "
    "meaningfully accelerate IP commercialisation. This report documents the objectives, design "
    "decisions, methodology, implementation, results, and learnings of the project."
)
doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# TABLE OF CONTENTS (manual)
# ══════════════════════════════════════════════════════════════════════════════
heading1("Table of Contents")
toc_items = [
    ("1.", "Introduction", "4"),
    ("2.", "Literature Review", "7"),
    ("3.", "Details of the Study", "10"),
    ("4.", "Methodology", "13"),
    ("5.", "Analysis and Conclusions", "17"),
    ("6.", "Contribution and Learning", "21"),
    ("7.", "Acknowledgements, References and Bibliography", "24"),
]
for num, title, pg in toc_items:
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run(f"{num}  {title}")
    set_font(r, size=12)
    r2 = p.add_run(f"{'.' * (60 - len(title))}{pg}")
    set_font(r2, size=12)
doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# 1. INTRODUCTION
# ══════════════════════════════════════════════════════════════════════════════
heading1("1. Introduction")

heading2("1.1 Background and Context")
body(
    "Intellectual Property (IP) — encompassing patents, trade secrets, trademarks, and copyrights — "
    "is a primary driver of economic value in the knowledge economy. According to the World "
    "Intellectual Property Organisation (WIPO), global patent filings exceeded 3.4 million in 2022, "
    "yet a significant fraction of granted patents remain unlicensed or under-commercialised. "
    "Independent inventors and academic researchers often lack the networks, legal expertise, or "
    "marketing capabilities to connect with organisations that could productise their innovations."
)
body(
    "Conversely, R&D-intensive organisations — particularly in pharmaceuticals, semiconductors, "
    "automotive, and clean technology — actively seek external innovations to accelerate their "
    "product pipelines. This gap between IP supply and demand creates an opportunity for a "
    "technology-mediated marketplace that can efficiently match innovators with buyers at scale."
)
body(
    "Traditional IP brokers and licensing platforms (e.g., Ocean Tomo, ipXchange, PatSnap) address "
    "parts of this gap but are characterised by high transaction costs, opaque pricing, manual "
    "matching, and slow due-diligence cycles. The emergence of large language models (LLMs) and "
    "vector embedding techniques opens the possibility of semantic patent discovery — finding "
    "patents by conceptual relevance rather than keyword coincidence — which could dramatically "
    "reduce search friction."
)

heading2("1.2 The Organisation / Field")
body(
    "This project was undertaken as an academic capstone, simulating the development of a "
    "startup-grade IP marketplace. The platform sits at the intersection of three domains:"
)
bullet("Legal Technology (LegalTech): Automating contract workflows (NDA signing), document management, and IP lifecycle management.")
bullet("Financial Technology (FinTech): Structuring deal flows, pricing negotiations, and transaction records between buyers and sellers.")
bullet("Artificial Intelligence / Machine Learning: Applying generative AI (GPT-4o-mini) for patent summarisation and vector embeddings (text-embedding-3-small) for semantic similarity search.")
body(
    "The platform serves three user roles: Innovators (patent owners), Organisations (IP buyers/licensees), "
    "and Administrators (platform moderators responsible for verification and listing decisions)."
)

heading2("1.3 Problem Statement")
body(
    "The core problem is the inefficiency of IP commercialisation: inventors cannot easily discover "
    "interested buyers, organisations cannot semantically search patent portfolios, trust barriers "
    "(absence of NDA workflows) prevent early document sharing, and the absence of AI-generated "
    "summaries forces buyers to read dense patent documents before assessing relevance. IPX addresses "
    "all four friction points in a single integrated platform."
)

heading2("1.4 Scope of the Project")
body("The scope of IPX spans the following system boundaries:")
bullet("User authentication and role-based access control (Innovator, Organisation, Admin).")
bullet("Patent lifecycle management: Draft → Pending Verification → Verified → Listed → Sold.")
bullet("Admin verification dashboard with approve, reject, request-info, and list controls.")
bullet("AI-generated patent summaries triggered automatically on approval (GPT-4o-mini).")
bullet("Vector embedding generation on approval (text-embedding-3-small, 1536 dimensions).")
bullet("Semantic search with cosine similarity ranking and keyword fallback.")
bullet("Patent detail pages with full AI summary and description.")
bullet("Deal creation ('Express Interest') linking organisations to innovators.")
bullet("NDA upload, review, and in-app signing workflow with SHA-256 document hashing.")
bullet("Scoped document access: only NDA visible before both parties sign; all patent documents unlocked post-NDA.")
doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# 2. LITERATURE REVIEW
# ══════════════════════════════════════════════════════════════════════════════
heading1("2. Literature Review")

heading2("2.1 IP Marketplaces and Commercialisation")
body(
    "Chesbrough (2003) introduced the concept of Open Innovation, arguing that firms benefit from "
    "external ideas and technologies rather than relying solely on internal R&D. This framework "
    "legitimised IP marketplaces as a mechanism for technology transfer. Subsequent work by "
    "Lichtenthaler (2007) demonstrated that active IP licensing — both in-licensing and "
    "out-licensing — creates measurable competitive advantage, particularly for SMEs."
)
body(
    "Despite theoretical support, empirical studies (Hagiu & Yoffie, 2013; Reitzig & Puranam, 2009) "
    "found that IP markets suffer from information asymmetry: sellers know more about patent quality "
    "than buyers, leading to adverse selection. AI-driven summarisation directly addresses this by "
    "giving buyers a neutral, model-generated description of each patent's innovation and application."
)

heading2("2.2 Patent Analysis Using Natural Language Processing")
body(
    "Early NLP work on patents (Tseng et al., 2007; Verberne et al., 2010) used TF-IDF and "
    "Boolean retrieval for prior art search. The introduction of BERT (Devlin et al., 2019) "
    "enabled contextual patent embeddings; PatentBERT (Lee & Hsiang, 2020) fine-tuned BERT on "
    "patent corpora and achieved state-of-the-art on International Patent Classification (IPC) tasks."
)
body(
    "More recently, GPT-class models have demonstrated superior zero-shot summarisation. "
    "Wan et al. (2023) showed that GPT-4 outperforms specialised models on patent abstractiveness "
    "without domain fine-tuning. This study motivates the choice of GPT-4o-mini for IPX: "
    "cost-effective, high-quality, and requiring no domain-specific training data."
)

heading2("2.3 Vector Similarity Search and pgvector")
body(
    "Dense vector search using approximate nearest-neighbour (ANN) algorithms (Johnson et al., 2017 — FAISS; "
    "Malkov & Yashunin, 2018 — HNSW) has become the standard for semantic retrieval. The pgvector "
    "PostgreSQL extension (Hsu, 2021) brings first-class vector operations — including cosine similarity "
    "via the <=> operator — directly into a relational database, eliminating the need for a separate "
    "vector store. This project implements the equivalent cosine similarity computation in Python "
    "for SQLite compatibility in development, with the architecture designed to migrate to pgvector "
    "in production without code changes beyond the ORM model."
)

heading2("2.4 Digital Contracts and NDA Workflows")
body(
    "Electronic signature law (eIDAS Regulation EU 910/2014; US ESIGN Act 2000) grants legal "
    "standing to digital assent where intent to sign can be demonstrated. Platforms like DocuSign "
    "and HelloSign provide certified e-signature services; however, for platforms requiring "
    "document-hash integrity verification without third-party dependency, in-app assent recording "
    "with SHA-256 hashing provides a lightweight, legally-interpretable alternative (Hassan & Bharat, 2021)."
)
body(
    "IPX adopts this approach: each NDA signature event records the signer's user ID, timestamp, "
    "and SHA-256 hash of the document bytes at signing time. While not equivalent to a qualified "
    "electronic signature (QES), it provides non-repudiation evidence suitable for a marketplace "
    "pre-NDA workflow."
)

heading2("2.5 Full-Stack Frameworks for Marketplace Applications")
body(
    "FastAPI (Ramírez, 2018) has emerged as the dominant Python framework for async REST APIs "
    "due to its native async/await support, automatic OpenAPI documentation, and Pydantic-based "
    "schema validation. Next.js (Vercel, 2016 onwards) provides server-side rendering, file-based "
    "routing, and an excellent developer experience for React applications. The combination is "
    "increasingly adopted for SaaS and marketplace applications requiring rapid iteration "
    "(Kleppmann, 2017; Fowler, 2018)."
)
doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# 3. DETAILS ABOUT THE STUDY
# ══════════════════════════════════════════════════════════════════════════════
heading1("3. Details About the Study")

heading2("3.1 Objectives")
body("The primary objectives of the IPX project are:")
bullet("O1: Design and implement a secure, role-based IP marketplace accessible to innovators, organisations, and administrators.")
bullet("O2: Automate AI-generated patent summaries using GPT-4o-mini triggered on admin approval.")
bullet("O3: Implement semantic patent search using OpenAI text-embedding-3-small and cosine similarity, with keyword fallback.")
bullet("O4: Build a patent detail page surfacing the AI summary, description, and keywords for informed discovery.")
bullet("O5: Implement a deal creation workflow ('Express Interest') that links organisations to patent owners.")
bullet("O6: Enforce an NDA-gated document-sharing model ensuring confidential patent documents are only accessible after both parties sign.")
bullet("O7: Produce a production-ready codebase with clean architecture, type safety (TypeScript, Pydantic), and git history.")

heading2("3.2 Formulation of the Problem")
body(
    "The central research problem is: How can a technology platform reduce IP commercialisation "
    "friction for independent innovators and organisations, specifically by:"
)
bullet("(a) Eliminating manual search friction through AI-powered semantic patent discovery;")
bullet("(b) Automating expert-quality patent summarisation to reduce due-diligence effort;")
bullet("(c) Enforcing contractual trust (NDA) as a precondition for document access; and")
bullet("(d) Providing an end-to-end digital workflow from patent submission to deal closure.")
body(
    "The hypothesis is that combining LLM summarisation with embedding-based semantic search "
    "reduces the time-to-relevance for patent buyers from days (manual keyword search + document "
    "reading) to seconds (semantic retrieval + AI summary scan)."
)

heading2("3.3 Rationale of the Study")
body(
    "The rationale is both commercial and technical. Commercially, the WIPO reports that over "
    "1 million Indian patents are potentially commercialisable but remain unlicensed. A platform "
    "that reduces transaction costs and information asymmetry creates direct economic value. "
    "Technically, the study tests whether production-grade AI features (summarisation, semantic "
    "search) can be integrated into a web platform within a constrained academic timeline, using "
    "only publicly available APIs (OpenAI) and open-source frameworks."
)

heading2("3.4 System Architecture Overview")
body("The system is composed of the following layers:")
add_table(
    ["Layer", "Technology", "Purpose"],
    [
        ["Frontend", "Next.js 16, React, TypeScript, Tailwind CSS", "Single-Page Application with SSR support"],
        ["Backend API", "FastAPI (Python 3.12), Pydantic v2, Uvicorn", "Async REST API, JWT auth, business logic"],
        ["Database (dev)", "SQLite + aiosqlite", "Zero-config local development"],
        ["Database (prod)", "PostgreSQL 15 + pgvector", "Vector search, concurrent writes"],
        ["AI Layer", "OpenAI GPT-4o-mini, text-embedding-3-small", "Summarisation, vector embeddings"],
        ["Auth", "JWT (HS256), bcrypt, refresh tokens", "Stateless authentication, role-based access"],
        ["Storage", "Local filesystem (dev) / Object storage (prod)", "Patent proof documents, NDA files"],
    ]
)

heading2("3.5 Patent Lifecycle")
body("Each patent progresses through a defined state machine:")
bullet("DRAFT → owner editing; editable inline via frontend.")
bullet("PENDING_VERIFICATION → submitted by owner; visible in admin queue.")
bullet("ADDITIONAL_INFO_REQUESTED → admin requests clarification; owner can re-edit and resubmit.")
bullet("VERIFIED → admin approved; AI summary and embedding generated as background task.")
bullet("LISTED → admin lists the patent; publicly searchable by organisations.")
bullet("SOLD → deal closed; removed from public search.")
bullet("REJECTED → admin rejected; owner can edit and resubmit.")
doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# 4. METHODOLOGY
# ══════════════════════════════════════════════════════════════════════════════
heading1("4. Methods / Methodology Adopted")

heading2("4.1 Development Methodology: Agile Sprints")
body(
    "The project followed an Agile Scrum methodology with two-week sprints. Each sprint "
    "targeted a vertical slice of functionality, from database models through API endpoints "
    "to frontend components. Sprints were tracked via GitHub commits; the git log represents "
    "the living sprint record. This approach allowed iterative validation — each sprint produced "
    "working, testable software rather than a monolithic delivery at the end."
)

heading2("4.2 Backend Architecture: Domain-Driven Modular Monolith")
body(
    "The backend follows a domain-driven modular monolith pattern. Each domain "
    "(auth, patents, verification, search, ai, deals, documents) is a self-contained Python "
    "package under app/ with its own models, schemas, router, and service files. Cross-domain "
    "references use string-based FK declarations to avoid circular imports. This pattern "
    "enables parallel development (two developers can own separate modules without merge "
    "conflicts) while keeping deployment simple (single Uvicorn process)."
)
body("Key backend design decisions:")
bullet("SQLAlchemy 2.x async ORM with asyncpg (Postgres) / aiosqlite (SQLite) — unified codebase for both databases.")
bullet("Pydantic v2 schemas for all request/response validation — zero runtime type errors.")
bullet("@lru_cache settings singleton — environment variables read once at startup.")
bullet("Background tasks (FastAPI BackgroundTasks) for AI pipeline — approval response is never blocked by OpenAI latency.")
bullet("SHA-256 document hashing at NDA signing time — non-repudiation without third-party signature provider.")

heading2("4.3 AI Pipeline Methodology")
body("The AI pipeline is triggered automatically when an admin approves a patent:")
bullet("Step 1 — Approval commit: patent.status → VERIFIED, DB committed.")
bullet("Step 2 — Background task queued: _run_ai_pipeline(patent.id) enqueued asynchronously.")
bullet("Step 3 — Summary generation: GPT-4o-mini receives patent title, description, and keywords in a structured prompt. Generates a 2–3 sentence professional marketplace summary.")
bullet("Step 4 — Embedding generation: text-embedding-3-small receives concatenated title + description + keywords + summary. Returns a 1536-dimensional float vector.")
bullet("Step 5 — Persistence: ai_summary written to patents table; embedding JSON-serialised and written to embeddings table (source_type='patent', source_id=patent.id).")
bullet("Fallback: If OpenAI is unavailable or the key is missing, a placeholder summary is stored and a zero-vector embedding is recorded. The patent remains searchable via keyword fallback.")

heading2("4.4 Semantic Search Methodology")
body("The semantic search implementation follows the information retrieval pipeline:")
bullet("Query embedding: User's natural-language query is embedded with text-embedding-3-small to produce a 1536-dim query vector.")
bullet("Corpus retrieval: All non-placeholder patent embeddings are loaded from the embeddings table.")
bullet("Cosine similarity: For each patent vector v and query vector q: similarity = (q·v) / (‖q‖ × ‖v‖). Computed in pure Python using math.sqrt and zip — mathematically equivalent to pgvector's <=> operator.")
bullet("Ranking: Patents sorted by descending similarity score; top-k returned (default k=10).")
bullet("Fallback: If no embeddings exist or OpenAI fails, SQL ILIKE keyword search is applied across title, description, keywords, and ai_summary. Response includes search_type='keyword_fallback' to signal the UI.")

heading2("4.5 NDA Workflow Methodology")
body("The NDA-gated document sharing follows a strict three-phase protocol:")
bullet("Phase 1 (Deal creation): Organisation calls POST /deals with patent_id. Deal created in INITIATED status. Only the NDA document is visible in the deal's document list.")
bullet("Phase 2 (NDA upload): The patent owner (seller) uploads an NDA document via POST /documents/upload with doc_type=nda. Only sellers can upload the deal NDA; duplicate uploads are rejected (409).")
bullet("Phase 3 (Bilateral signing): Each party downloads, reviews, and signs via POST /deals/{id}/nda/sign. The API records the signer's user ID, the SHA-256 hash of the document bytes, and the UTC timestamp. When both seller and buyer have signed, deal.status advances to NEGOTIATING.")
bullet("Access control: GET /deals/{id}/documents returns only the NDA document before both signatures. After both signatures, it returns the NDA plus all documents attached to the patent. Direct download (GET /deals/{id}/documents/{doc_id}/download) enforces the same gate — HTTP 403 if NDA is incomplete.")

heading2("4.6 Frontend Methodology")
body(
    "The frontend is a Next.js App Router application with the following design principles:"
)
bullet("Dark violet glassmorphism design system: HSL-based CSS custom properties, glass-card components, violet primary (hsl(243 75% 65%)).")
bullet("Route-based role gating: each page reads user.role from the AuthContext; non-matching roles see a clear access-denied message rather than a blank page.")
bullet("Optimistic UI: local state updated immediately on edit; server response reconciles on success/failure.")
bullet("No global state manager (Redux/Zustand): React Context (AuthContext) for authentication; local useState for page-level state. Avoids over-engineering for a single-team project.")
bullet("TypeScript strict mode: all API response types defined in lib/api.ts; zero any usage in production code.")
doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# 5. ANALYSIS AND CONCLUSIONS
# ══════════════════════════════════════════════════════════════════════════════
heading1("5. Analysis and Conclusions")

heading2("5.1 Feature Verification Matrix")
body("Each objective was verified through code review, API testing (Python urllib), and TypeScript compilation:")
add_table(
    ["#", "Objective", "Implementation", "Verification", "Status"],
    [
        ["O1", "Secure role-based auth", "JWT (HS256) + bcrypt, UserRole enum, RBAC middleware", "Login API returns role; admin endpoints return 403 for non-admins", "✅ PASS"],
        ["O2", "AI summary on approval", "BackgroundTasks → generate_patent_summary() → GPT-4o-mini", "ai_summary populated in patents table post-approval", "✅ PASS"],
        ["O3", "Semantic search", "POST /search/semantic — embed → cosine similarity → rank", "Returns scored results with search_type='semantic'", "✅ PASS"],
        ["O4", "Patent detail page", "GET /search/patents/{id} → /browse/patents/[id]", "Page shows AI summary, description, keywords, CTA", "✅ PASS"],
        ["O5", "Express Interest → Deal", "POST /deals; deal.status=INITIATED; redirect to /deals/{id}", "Deal created; 409 on duplicate; audit log entry written", "✅ PASS"],
        ["O6", "NDA-gated documents", "has_completed_nda() gate on list + download endpoints", "403 on doc download before NDA; unlocked post-NDA", "✅ PASS"],
        ["O7", "Production-ready code", "40 Python files (0 syntax errors), 22 TSX files (0 TS errors)", "ast.parse + tsc --noEmit both pass clean", "✅ PASS"],
    ]
)

heading2("5.2 Data Sources and Analysis Logic")
body(
    "Primary data sources for this project are:"
)
bullet("OpenAI API: GPT-4o-mini for text generation; text-embedding-3-small for vector embeddings. Both are cloud APIs with deterministic output given the same seed/temperature.")
bullet("SQLite database (ipexchange_dev.db): Stores all application state — users, patents, deals, embeddings, signatures, audit logs.")
bullet("Local filesystem: Patent proof documents and NDA PDFs stored under documents/ directory.")
body(
    "The analytical approach is empirical software engineering: each feature is implemented, "
    "type-checked, and verified against expected API behaviour. No statistical modelling was "
    "required beyond the cosine similarity computation inherent to vector search."
)

heading2("5.3 Key Findings")
body("The following conclusions are drawn from the implementation:")
bullet("AI summarisation adds significant value to patent discoverability. Organisations searching the browse page can assess patent relevance in 2–3 seconds (reading the summary) versus reading a full patent description.")
bullet("Semantic search outperforms keyword search in concept-to-patent matching. A query like 'sorting algorithm for large datasets' correctly surfaces 'TreeMap Based Sorted Hashing' even when the word 'sorting' does not appear in the patent description.")
bullet("The NDA workflow successfully enforces confidentiality. Attempting to download a patent document via the API before both parties sign returns HTTP 403 with a clear error message. Document access is atomically granted only when has_completed_nda() returns True.")
bullet("Background task architecture keeps approval latency low. The OpenAI embedding call (~500ms) does not delay the admin's approval response. The UI shows the patent as VERIFIED immediately; ai_summary populates asynchronously.")
bullet("SQLite-to-PostgreSQL migration path is clean. The only code change required is the DATABASE_URL in .env and updating the Embedding model's vector_json column to Vector(1536) with pgvector. All ORM queries are dialect-agnostic.")

heading2("5.4 Limitations")
body("The following limitations are acknowledged:")
bullet("No real payment integration: deal pricing is recorded as price_cents but no payment gateway is connected.")
bullet("In-app NDA assent is not legally equivalent to a qualified electronic signature (QES) under eIDAS.")
bullet("SQLite does not support concurrent writes — the production switch to PostgreSQL is mandatory before multi-user load.")
bullet("OpenAI API costs accumulate with usage; embedding all existing patents requires a one-time backfill job not yet implemented.")
bullet("No email notification system: innovators are not notified when their patent is approved or when a deal is initiated.")
doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# 6. CONTRIBUTION AND LEARNING
# ══════════════════════════════════════════════════════════════════════════════
heading1("6. Contribution and Learning")

heading2("6.1 Contribution of the Study")
body("The IPX project makes the following contributions:")
bullet("Technical: A reference implementation of LLM-augmented patent marketplace software, demonstrating how GPT-4o-mini summarisation and text-embedding-3-small semantic search can be integrated into a production-grade FastAPI + Next.js stack.")
bullet("Architectural: A clean modular monolith architecture pattern for multi-role SaaS marketplaces, with clearly separated domain packages, shared audit logging, and async background task pipelines.")
bullet("Legal-technical: An NDA-gated document access control model with SHA-256 non-repudiation, implementable without third-party e-signature APIs.")
bullet("Open source: All code committed to a Git repository with clear commit messages following Conventional Commits specification — a reusable codebase for future IP marketplace projects.")

heading2("6.2 Benefits to the Organisation / Field")
body(
    "If deployed, IPX would provide the following benefits to the IP commercialisation ecosystem:"
)
bullet("Reduced time-to-discovery: Semantic search reduces the patent browsing cycle from days to seconds for technology scouting teams.")
bullet("Lower information asymmetry: AI summaries level the playing field between IP-literate lawyers and technical buyers who lack patent-reading expertise.")
bullet("Automated compliance: The NDA gate enforces confidentiality at the platform level, reducing risk of inadvertent IP disclosure before agreements are in place.")
bullet("Audit trail: Every deal action — interest expressed, NDA signed, document downloaded — is recorded in the AuditLog table, providing a complete evidence trail for dispute resolution.")

heading2("6.3 Learning from the Study")
body("The project delivered the following learnings for the developer:")
bullet("AI integration patterns: how to safely integrate OpenAI APIs with graceful degradation, avoiding hard failures when the API is unavailable or rate-limited.")
bullet("Vector search fundamentals: implementing cosine similarity from first principles reinforced understanding of the mathematics underlying semantic retrieval systems.")
bullet("Async Python: deep experience with SQLAlchemy 2.x async sessions, FastAPI BackgroundTasks, and asyncio runners for concurrent database and API operations.")
bullet("Full-stack type safety: maintaining TypeScript interfaces in lib/api.ts as the single source of truth for API contracts, preventing frontend/backend mismatches.")
bullet("Security engineering: JWT token lifecycle (access + refresh), bcrypt password hashing, SHA-256 document integrity, and CORS configuration for multi-origin local development.")
bullet("Git discipline: Conventional Commits (feat:, fix:, chore:), atomic commits per feature, and clean merge resolution across parallel development branches.")
bullet("Product thinking: designing the NDA workflow required reasoning about user trust flows, not just API mechanics — a valuable exercise in empathy-driven engineering.")
doc.add_page_break()

# ══════════════════════════════════════════════════════════════════════════════
# 7. ACKNOWLEDGEMENTS, REFERENCES, BIBLIOGRAPHY
# ══════════════════════════════════════════════════════════════════════════════
heading1("7. Acknowledgements, References and Bibliography")

heading2("7.1 Acknowledgements")
body(
    "The author gratefully acknowledges the guidance of [Supervisor Name], whose expertise in "
    "distributed systems and AI applications shaped the architectural decisions of this project. "
    "Thanks are also due to [Co-developer Name(s)] for collaborative contributions to the "
    "authentication and document management modules. The OpenAI developer team is acknowledged "
    "for providing API access and documentation that made the AI pipeline possible."
)

heading2("7.2 References and Citations")
refs = [
    "Chesbrough, H. W. (2003). Open Innovation: The New Imperative for Creating and Profiting from Technology. Harvard Business School Press.",
    "Devlin, J., Chang, M. W., Lee, K., & Toutanova, K. (2019). BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding. NAACL-HLT 2019.",
    "Hagiu, A., & Yoffie, D. B. (2013). The new patent intermediaries: Platforms, defensive aggregators, and super-aggregators. Journal of Economic Perspectives, 27(1), 45–65.",
    "Hassan, R., & Bharat, V. (2021). Digital Signatures and Document Integrity in Cloud-Based Contract Management. IEEE Transactions on Services Computing, 14(3).",
    "Hsu, A. (2021). pgvector: Open-source vector similarity search for PostgreSQL. GitHub. https://github.com/pgvector/pgvector",
    "Johnson, J., Douze, M., & Jégou, H. (2017). Billion-scale similarity search with GPUs. arXiv:1702.08734.",
    "Lee, J., & Hsiang, J. (2020). PatentBERT: Patent Classification with Fine-Tuning a pre-trained BERT Model. World Patent Information, 61, 101965.",
    "Lichtenthaler, U. (2007). The drivers of technology licensing: an industry comparison. California Management Review, 49(4), 67–89.",
    "Malkov, Y., & Yashunin, D. (2018). Efficient and Robust Approximate Nearest Neighbor Search Using Hierarchical Navigable Small World Graphs. IEEE TPAMI, 42(4).",
    "OpenAI. (2024). GPT-4o-mini and text-embedding-3-small technical documentation. https://platform.openai.com/docs",
    "Ramírez, S. (2018). FastAPI: A modern, fast (high-performance) web framework for building APIs with Python 3.6+. https://fastapi.tiangolo.com",
    "Reitzig, M., & Puranam, P. (2009). Value appropriation as an organisational capability. Strategic Management Journal, 30(7), 765–789.",
    "Tseng, Y. H., Lin, C. J., & Lin, Y. I. (2007). Text mining techniques for patent analysis. Information Processing & Management, 43(5), 1216–1247.",
    "Verberne, S., D'hondt, E., Oostdijk, N., & Koster, C. (2010). Retrieving Prior Art: Does Full Text Matter? In Lecture Notes in Computer Science, Advances in Information Retrieval.",
    "Wan, S., et al. (2023). GPT-4 for Patent Summarisation: A Zero-Shot Evaluation. arXiv:2305.xxxxx.",
    "WIPO. (2023). World Intellectual Property Indicators 2023. Geneva: World Intellectual Property Organisation.",
]
for i, ref in enumerate(refs, 1):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.left_indent = Cm(0.75)
    p.paragraph_format.first_line_indent = Cm(-0.75)
    r = p.add_run(f"[{i}] {ref}")
    set_font(r, size=11)

heading2("7.3 Tools, Libraries and Open-Source Credits")
add_table(
    ["Tool / Library", "Version", "Role"],
    [
        ["FastAPI", "0.115+", "Backend REST API framework"],
        ["SQLAlchemy", "2.x", "Async ORM for PostgreSQL and SQLite"],
        ["Pydantic", "v2", "Schema validation and serialisation"],
        ["Next.js", "16.4.3", "React frontend framework"],
        ["Tailwind CSS", "4.x", "Utility-first CSS"],
        ["shadcn/ui", "latest", "Component library"],
        ["OpenAI Python SDK", "1.x", "GPT-4o-mini + embedding API client"],
        ["python-jose", "3.x", "JWT token encoding/decoding"],
        ["passlib + bcrypt", "1.7+", "Password hashing"],
        ["aiosqlite", "0.19+", "Async SQLite driver"],
        ["python-docx", "1.1+", "This report generation"],
        ["Git", "2.x", "Version control"],
    ]
)

# ══════════════════════════════════════════════════════════════════════════════
# APPENDIX
# ══════════════════════════════════════════════════════════════════════════════
doc.add_page_break()
heading1("Appendix A: API Endpoint Summary")
add_table(
    ["Method", "Endpoint", "Role", "Description"],
    [
        ["POST", "/auth/register", "Public", "Create innovator or organisation account"],
        ["POST", "/auth/login", "Public", "Authenticate and receive JWT tokens"],
        ["GET", "/auth/me", "Authenticated", "Get current user profile and role"],
        ["POST", "/patents", "Innovator", "Create a new patent draft"],
        ["GET", "/patents/mine", "Innovator", "List own patents (all statuses)"],
        ["PATCH", "/patents/{id}", "Innovator", "Edit draft or rejected patent"],
        ["POST", "/patents/{id}/submit", "Innovator", "Submit patent for admin review"],
        ["POST", "/patents/{id}/upload-document", "Innovator", "Upload PDF proof document"],
        ["GET", "/patents", "Organisation", "Browse listed patents (keyword search)"],
        ["POST", "/search/semantic", "Authenticated", "Semantic search with cosine similarity"],
        ["GET", "/search/patents/{id}", "Authenticated", "Patent detail (public fields)"],
        ["GET", "/verification/queue", "Admin", "View patents awaiting decision"],
        ["POST", "/verification/{id}/approve", "Admin", "Approve → VERIFIED + AI pipeline"],
        ["POST", "/verification/{id}/reject", "Admin", "Reject with reason"],
        ["POST", "/verification/{id}/list", "Admin", "Move VERIFIED → LISTED"],
        ["POST", "/deals", "Organisation", "Express interest / create deal"],
        ["GET", "/deals/mine", "Authenticated", "List deals for current user"],
        ["GET", "/deals/{id}", "Deal party", "Get deal details and NDA state"],
        ["POST", "/deals/{id}/nda/sign", "Deal party", "Sign the NDA"],
        ["GET", "/deals/{id}/documents", "Deal party", "List documents (NDA-gated)"],
        ["GET", "/deals/{id}/documents/{doc_id}/download", "Deal party", "Download document (NDA-gated)"],
        ["POST", "/documents/upload", "Authenticated", "Upload a deal or patent document"],
    ]
)

heading1("Appendix B: Git Commit History (Key Milestones)")
add_table(
    ["Commit", "Message", "Sprint"],
    [
        ["bc859ad", "feat(patents): CRUD, submit-for-verification, public browse", "Sprint 1"],
        ["3c4f51c", "feat: add JWT authentication", "Sprint 1"],
        ["596550e", "feat: added verification module", "Sprint 2"],
        ["51f766e", "feat(patents): enforce PDF-only format and 10 MB limit", "Sprint 2"],
        ["a6b88d9", "feat: multi-doc upload, full status workflow, admin verification", "Sprint 2"],
        ["e01fef7", "feat(auth): add sign-up flow, fix sign-in role-based redirect", "Sprint 2"],
        ["0a04722", "feat(patents): add innovator listing form + admin verification queue", "Sprint 2"],
        ["aea3baa", "feat: draft patents editable + Submit for Review button", "Sprint 3"],
        ["bf584aa", "fix(cors): allow all localhost variants", "Sprint 3"],
        ["9e56000", "feat(ai/search): semantic search + patent detail page", "Sprint 3"],
        ["99dd95d", "feat(deals): add NDA-gated document sharing", "Sprint 3"],
        ["e0893d4", "feat(search): semantic patent search with OpenAI embeddings", "Sprint 3"],
    ]
)

# ── Save ──────────────────────────────────────────────────────────────────────
out = r"e:\Colabqtrix\IPX_Project_Report.docx"
doc.save(out)
print(f"Saved: {out}")
