from concurrent.futures import ThreadPoolExecutor, as_completed
import time

from . import db, llm, matching, resume, sources
from .config import CFG


def _fetch_one(c):
    return c, sources.fetch(c["ats"], c["slug"])


def collect(con, company: str | None = None, on_progress=None) -> int:
    q = "SELECT * FROM companies WHERE active=1"
    args = ()
    if company:
        q += " AND (slug=? OR lower(name)=lower(?))"
        args = (company, company)
    rows = con.execute(q, args).fetchall()
    total = len(rows)
    done = 0
    total_new = 0
    try:
        profile = resume.get_profile(user_id=1, con=con) or None
    except Exception:
        profile = None

    workers = 1 if total <= 1 else int(CFG.get("coleta", {}).get("paralelo", 8))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_fetch_one, c): c for c in rows}
        for fut in as_completed(futs):
            c = futs[fut]
            done += 1
            try:
                _, jobs = fut.result()
            except Exception as e:
                con.execute("UPDATE companies SET last_error=? WHERE id=?", (str(e)[:300], c["id"]))
                con.commit()
                print(f"  ! {c['name']:<25} erro: {str(e)[:80]}")
                if on_progress:
                    on_progress(done, total, total_new, c["name"])
                continue
            kept = [
                j for j in jobs
                if matching.title_ok(j.title, j.description)
                and matching.career_match_ok(j.title, profile)
                and matching.location_ok(j.location, j.remote, j.description)
            ]
            new = db.save_jobs(con, c["id"], kept, fetched_any=len(jobs) > 0)
            if c["ats"] == "linkedin":
                try:
                    from .sources import linkedin
                    closed = linkedin.prune_stale_open_jobs(con)
                    if closed:
                        print(f"    ↳ {closed} vagas antigas/encerradas/+100 cand do LinkedIn fechadas")
                except Exception:
                    pass
            total_new += new
            print(f"  {c['name']:<25} {len(jobs):4d} vagas, {len(kept):3d} remotas/compatíveis, {new:3d} novas")
            if on_progress:
                on_progress(done, total, total_new, c["name"])
    db.deduplicate_open_jobs(con)
    return total_new


def run(company: str | None = None, use_ai: bool = True):
    con = db.connect()
    if not con.execute("SELECT 1 FROM companies LIMIT 1").fetchone():
        from . import companies
        print("Importando lista inicial de empresas...")
        companies.import_all(con)
    print("Coletando vagas...")
    new = collect(con, company)
    print(f"{new} vagas novas.")
    if not use_ai:
        return
    if not llm.available():
        print("Nenhuma IA disponível: pulei o matching. Configure GEMINI_API_KEY/OPENROUTER_API_KEY ou abra o Ollama.")
        return
    evaluate(con)


def evaluate(con=None, limit: int | None = None, user_id: int = 1):
    con = con or db.connect()
    profile = resume.get_profile(user_id=user_id, con=con)
    if not profile:
        return 0
    matching.stage1(con, profile, resume.profile_query_text(profile), user_id=user_id)
    print("Etapa 2: avaliando as melhores vagas com a IA...")
    n = matching.stage2(con, profile, limit, user_id=user_id)
    print(f"{n} vagas avaliadas.")
    return n
