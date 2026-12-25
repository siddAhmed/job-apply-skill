#!/usr/bin/env python3
"""Score and rank fresh candidates from jobs/candidates.json."""
import json, os, re, sys
from pathlib import Path
ROOT = str(Path(os.environ.get("JOB_AUTOMATION_ROOT") or str(Path.cwd())).resolve())
try:
    _AB = json.loads((Path(ROOT) / "profile" / "answer-bank.json").read_text(encoding="utf-8"))
except Exception:
    _AB = {}
SALARY_FLOOR = ((_AB.get("compensation") or {}).get("salary_floor_annual") or 1000000)
HOME_CITY = (((_AB.get("personal") or {}).get("current_location") or {}).get("city") or "").lower()

SKILL_WORDS = [
    "python","rag","graphrag","llm","llms","langchain","langgraph","fastapi","agentic","ai agent","agents",
    "azure","openai","prompt","embedding","vector","retrieval","postgresql","postgres","react","next.js",
    "node","typescript","javascript","aws","gcp","terraform","docker","microservices","api","rest",
    "machine learning","genai","generative ai","nlp","llamaindex","crewai","langsmith","evaluation",
    "pydantic","django","flask","sql","python developer","full stack","full-stack","backend","golang","go",
]
SKIP_BOARDS = {"linkedin","workday","successfactors","oraclecloud","amazon","apple","phenompeople","avature"}
GOOD_BOARDS = {"greenhouse","lever","ashby","workable","smartrecruiters","recruitee","teamtailor","hiringcafe","dover","keka","zohorecruit","eightfold","breezyhr","manatal","recruiterflow","gem","greythr","trakstar","salesforce_frecruit","zwayam","wpjobopenings","darwinbox","gohire","recooty","apploi"}

def score(c):
    role = (c.get("role") or "").lower()
    desc = (c.get("description_text") or "").lower()
    text = role + " " + desc
    s = 0
    # role relevance
    if any(k in role for k in ["ai engineer","applied ai","generative ai","genai","llm","machine learning","ml engineer"]): s += 4
    elif any(k in role for k in ["forward deployed","ai software","ai developer","ai/ml","ai consulting","software engineer","software developer","python","backend","full stack","full-stack","fullstack"]): s += 3
    elif any(k in role for k in ["data science","data engineer"]): s += 1
    else: s -= 3
    # skills overlap
    hits = sum(1 for w in SKILL_WORDS if w in text)
    s += min(hits, 12) * 0.4
    if "rag" in text: s += 1
    if "python" in text: s += 1
    if any(w in text for w in ["agentic","ai agent","multi-agent","llm"]): s += 1
    # yoe
    y = (c.get("yoe_range") or {}).get("min")
    if y is None: s += 0
    elif y <= 2: s += 3
    elif y == 3: s += 0
    elif y >= 4: s -= 5
    lvl = (c.get("experience_level") or "")
    if lvl in ("Entry-Level","Junior / Associate"): s += 2
    elif lvl == "Mid-Level": s += 1
    elif lvl in ("Senior","Principal / Staff / Lead","Executive"): s -= 4
    # location
    loc = (c.get("location") or "").lower()
    if (HOME_CITY and HOME_CITY in loc) or "india" in loc or any(x in loc for x in ["mumbai","pune","bangalore","bengaluru","hyderabad","chennai","noida","gurgaon","gurugram","delhi","navi mumbai","ahmedabad","kolkata","jaipur","kochi","coimbatore","jamshedpur","ernakulam","indore","chandigarh","bhubaneswar","kozhikode"]):
        s += 2
    elif any(x in loc for x in ["united states","san francisco","london","singapore","dubai","saudi","usa","new york"]):
        s -= 6
    # salary
    sal = c.get("salary_range")
    if isinstance(sal, dict) and sal.get("currency") == "INR" and sal.get("period","").startswith("year"):
        if (sal.get("max") or 0) < SALARY_FLOOR: s -= 8
        else: s += 2
    if isinstance(sal, dict) and sal.get("currency") == "USD" and sal.get("period") == "hourly": s -= 3
    # board
    if c.get("board") in SKIP_BOARDS: s -= 6
    if c.get("board") in GOOD_BOARDS: s += 1
    # description availability
    if len(desc) < 300: s -= 2
    return round(s, 1)

def main():
    d = json.load(open(os.path.join(ROOT, "jobs", "candidates.json"), encoding="utf-8"))
    for c in d["candidates"]:
        c["score"] = score(c)
    d["candidates"].sort(key=lambda c: -c["score"])
    json.dump(d, open(os.path.join(ROOT, "jobs", "candidates.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    min_score = float(sys.argv[2]) if len(sys.argv) > 2 else 0
    i = 0
    for c in d["candidates"]:
        if c["score"] < min_score: continue
        if i >= n: break
        print(f"{i:3} s={c['score']:5} | {str(c.get('board')):15} | {str(c.get('company'))[:24]:24} | {str(c.get('role'))[:46]:46} | {str(c.get('location'))[:26]:26} | {c.get('experience_level')} | {c.get('yoe_range')} | {c.get('salary_range')}")
        i += 1

if __name__ == "__main__":
    main()
