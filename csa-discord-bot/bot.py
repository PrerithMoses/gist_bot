"""
Discord-Based CSA Paper Summarizer Bot (Py-Cord 2.6+)
----------------------------------------------------
Now supports summarizing both:
- Research papers via URL (like arXiv)
- Uploaded PDF files directly

Commands:
  /about       → Bot info
  /summarize   → Summarize a research paper or uploaded report
  /explain     → Explain a CSA concept
"""

import os, io, re, time, asyncio, logging, sqlite3, requests
from dataclasses import dataclass
from typing import Optional
import discord
from discord.ext import commands
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from sumy.parsers.plaintext import PlaintextParser
from sumy.nlp.tokenizers import Tokenizer
from sumy.summarizers.text_rank import TextRankSummarizer

# ---------------- CONFIG ----------------
load_dotenv()
logging.basicConfig(level=logging.INFO)

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
MAX_PDF_MB = int(os.getenv("MAX_PDF_MB", "35"))
USER_RATE_LIMIT_SEC = int(os.getenv("USER_RATE_LIMIT_SEC", "25"))
GUILD_RATE_LIMIT_SEC = int(os.getenv("GUILD_RATE_LIMIT_SEC", "5"))
DB_PATH = os.getenv("BOT_DB_PATH", "csa_summ_cache.sqlite3")

# ---------------- CACHE -----------------
class Cache:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS ratelimit (
                scope TEXT,
                id TEXT,
                last_ts REAL,
                PRIMARY KEY(scope, id)
            )
        """)
        self.conn.commit()

    def too_soon(self, scope: str, id_: str, cooldown: int) -> bool:
        cur = self.conn.cursor()
        cur.execute("SELECT last_ts FROM ratelimit WHERE scope=? AND id=?", (scope, id_))
        row = cur.fetchone()
        now = time.time()
        if row and now - row[0] < cooldown:
            return True
        self.conn.execute("REPLACE INTO ratelimit(scope,id,last_ts) VALUES(?,?,?)",
                          (scope, id_, now))
        self.conn.commit()
        return False

cache = Cache(DB_PATH)

# ---------------- PDF TO TEXT ------------
def download_pdf(url: str) -> bytes:
    r = requests.get(url, stream=True, timeout=60)
    total = int(r.headers.get("content-length", 0))
    if total and total > MAX_PDF_MB * 1024 * 1024:
        raise ValueError("PDF too large")
    buf = io.BytesIO()
    for chunk in r.iter_content(8192):
        buf.write(chunk)
    return buf.getvalue()

def pdf_to_text(pdf_bytes: bytes) -> str:
    try:
        from pdfminer.high_level import extract_text
        text = extract_text(io.BytesIO(pdf_bytes))
        if text and len(text.strip()) > 200:
            return text
    except Exception:
        pass
    import PyPDF2
    reader = PyPDF2.PdfReader(io.BytesIO(pdf_bytes))
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n".join(pages)

# ---------------- PAPER RESOLVE ----------
@dataclass
class Paper:
    title: str
    pdf_url: str
    source: str

def resolve_paper(identifier: str) -> Optional[Paper]:
    identifier = identifier.strip()
    if "arxiv.org" in identifier:
        m = re.search(r"\d{4}\.\d{4,5}", identifier)
        if m:
            pdf = f"https://arxiv.org/pdf/{m.group(0)}.pdf"
            return Paper(title=f"arXiv {m.group(0)}", pdf_url=pdf, source="arXiv")

    if identifier.lower().endswith(".pdf"):
        return Paper(title="Direct PDF", pdf_url=identifier, source="Direct PDF")

    try:
        html = requests.get(identifier, timeout=20).text
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            if a["href"].lower().endswith(".pdf"):
                pdf = a["href"]
                if not pdf.startswith("http"):
                    pdf = requests.compat.urljoin(identifier, pdf)
                title = soup.title.string if soup.title else "Paper"
                return Paper(title=title, pdf_url=pdf, source="Website")
    except Exception:
        pass
    return None

# ---------------- SUMMARIZER -------------
def summarize_text(text: str, max_words: int = 250, ratio: float = 0.2) -> str:
    parser = PlaintextParser.from_string(text, Tokenizer("english"))
    summarizer = TextRankSummarizer()
    sentences = parser.document.sentences
    count = max(3, int(len(sentences) * ratio))
    summary_sentences = summarizer(parser.document, count)
    words = []
    for s in summary_sentences:
        words.extend(str(s).split())
        if len(words) >= max_words:
            break
    return " ".join(words[:max_words]) + "..."

# ---------------- DISCORD BOT ------------
intents = discord.Intents.default()
bot = commands.Bot(command_prefix="!", intents=intents)

def rate_limited(user_id, guild_id):
    if cache.too_soon("user", str(user_id), USER_RATE_LIMIT_SEC):
        return f"⏳ Wait {USER_RATE_LIMIT_SEC}s before your next request."
    if guild_id and cache.too_soon("guild", str(guild_id), GUILD_RATE_LIMIT_SEC):
        return f"⏳ This server is cooling down ({GUILD_RATE_LIMIT_SEC}s)."
    return None

# ---- /about ----
@bot.slash_command(description="Show bot information")
async def about(ctx):
    await ctx.respond("**CSA Paper Summarizer Bot**\nSummarizer: TextRank\nSource: Python + Py-Cord")

# ---- /summarize ----
@bot.slash_command(description="Summarize a research paper or uploaded report")
async def summarize(
    ctx,
    paper_url_or_arxiv: Optional[str] = None,
    file: Optional[discord.Attachment] = None,
    max_words: Optional[int] = 250
):
    rl = rate_limited(ctx.author.id, ctx.guild_id)
    if rl:
        await ctx.respond(rl, ephemeral=True)
        return

    await ctx.defer()
    try:
        # 🧩 If a file was uploaded
        if file:
            if not file.filename.lower().endswith(".pdf"):
                await ctx.followup.send("❌ Please upload a PDF file.")
                return
            pdf_bytes = await file.read()
            text = pdf_to_text(pdf_bytes)
            summary = await asyncio.to_thread(summarize_text, text, max_words)
            await ctx.followup.send(f"**Uploaded File:** {file.filename}\n\n{summary[:1800]}")
            return

        # 🧩 Otherwise, use the URL path
        if not paper_url_or_arxiv:
            await ctx.followup.send("❌ Please provide a paper URL or upload a file.")
            return

        paper = resolve_paper(paper_url_or_arxiv)
        if not paper:
            await ctx.followup.send("❌ Could not resolve that link.")
            return

        pdf = download_pdf(paper.pdf_url)
        text = pdf_to_text(pdf)
        summary = await asyncio.to_thread(summarize_text, text, max_words)
        msg = f"**{paper.title}** ({paper.source})\n\n{summary}\n\n📄 PDF: <{paper.pdf_url}>"
        await ctx.followup.send(msg[:1900])

    except Exception as e:
        await ctx.followup.send(f"❌ Error: {e}")

# ---- /explain ----
@bot.slash_command(description="Explain a CSA concept")
async def explain(ctx, concept: str):
    concepts = {
        "pipeline": "Splits instruction execution into stages (IF, ID, EX, MEM, WB) to overlap and speed up processing.",
        "cache coherence": "Ensures consistency among multi-core CPU caches (protocols like MESI).",
        "virtual memory": "Maps virtual to physical addresses using page tables and TLB for isolation and efficiency.",
        "branch prediction": "Predicts branches to keep the pipeline full; mispredictions flush the pipeline.",
        "out-of-order": "Executes instructions as operands are ready using reservation stations and reorder buffers.",
        "superscalar": "Allows multiple instructions to execute per clock cycle via parallel functional units.",
        "dma": "Direct Memory Access allows peripherals to read/write memory without CPU involvement.",
        "tlb": "Translation Lookaside Buffer speeds up virtual-to-physical address translation.",
        "bus arbitration": "Decides which device gains control of the system bus when multiple request access.",
        "risc vs cisc": "RISC uses fewer simple instructions; CISC uses more complex instructions per operation.",
    }
    key = concept.lower()
    msg = concepts.get(key, "❓ Unknown concept. Try: pipeline, cache coherence, virtual memory, branch prediction, out-of-order, dma, tlb, bus arbitration, risc vs cisc.")
    await ctx.respond(msg)

# ---------------- EVENTS ----------------
@bot.event
async def on_ready():
    try:
        synced = await bot.sync_commands()
        print(f"✅ Synced {len(synced)} command(s)")
    except Exception as e:
        print(f"❌ Sync failed: {e}")
    print(f"✅ Logged in as {bot.user}")

# ---------------- RUN --------------------
if __name__ == "__main__":
    if not DISCORD_TOKEN:
        raise SystemExit("❌ Missing DISCORD_TOKEN in .env file")
    bot.run(DISCORD_TOKEN)
