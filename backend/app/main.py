from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session
from .db import Base, engine, get_db
from .models import Project, Conversation, CodeVersion
from .agent import generate, modify, AgentError, clean_html
from .config import settings

Base.metadata.create_all(bind=engine)
app=FastAPI(title="Mini Atdemo API",version="1.0.0")
app.add_middleware(CORSMiddleware,allow_origins=[origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()],allow_methods=["*"],allow_headers=["*"])

class ProjectIn(BaseModel): prompt: str=Field(min_length=1,max_length=10000)
class MessageIn(BaseModel): message: str=Field(min_length=1,max_length=10000)

def pack(p,db:Session,version_numbers=None):
    current=None
    if p.current_version_id:
        current=db.query(CodeVersion.number,CodeVersion.html).filter(CodeVersion.id==p.current_version_id).first()
    version=(version_numbers or {}).get(p.current_version_id,0) if version_numbers is not None else (current.number if current else 0)
    return {"id":p.id,"name":p.name,"prompt":p.prompt,"analysis":p.analysis,"plan":p.plan,"current_version_id":p.current_version_id,"version":version,"html":current.html if current else "","created_at":p.created_at.isoformat()}

def next_version_number(db:Session,project_id:str):
    latest=db.query(func.max(CodeVersion.number)).filter(CodeVersion.project_id==project_id).scalar()
    return (latest or 0)+1

def get_project(pid,db):
    p=db.get(Project,pid)
    if not p: raise HTTPException(404,"Project not found")
    return p

@app.get("/api/v1/health")
def health(): return {"status":"ok"}

@app.post("/api/v1/projects")
def create(body:ProjectIn,db:Session=Depends(get_db)):
    p=Project(prompt=body.prompt,name=body.prompt[:60]); db.add(p); db.flush(); db.add(Conversation(project_id=p.id,role="user",content=body.prompt)); db.commit(); db.refresh(p); return pack(p,db)

@app.get("/api/v1/projects")
def projects(db:Session=Depends(get_db)):
    items=db.query(Project).order_by(Project.created_at.desc()).all()
    current_ids=[item.current_version_id for item in items if item.current_version_id]
    version_numbers=dict(db.query(CodeVersion.id,CodeVersion.number).filter(CodeVersion.id.in_(current_ids)).all()) if current_ids else {}
    return [pack(item,db,version_numbers) for item in items]

@app.get("/api/v1/projects/{pid}")
def project(pid:str,db:Session=Depends(get_db)): return pack(get_project(pid,db),db)

@app.post("/api/v1/projects/{pid}/generate")
async def do_generate(pid:str,db:Session=Depends(get_db)):
    p=get_project(pid,db)
    try: analysis,plan,html=await generate(p.prompt); html=clean_html(html)
    except AgentError as e: raise HTTPException(502,str(e))
    p.analysis=analysis;p.plan=plan;v=CodeVersion(project_id=p.id,number=next_version_number(db,p.id),html=html);db.add(v);db.flush();p.current_version_id=v.id;db.add(Conversation(project_id=p.id,role="assistant",content=f"\u5206\u6790\uff1a{analysis}\n\n\u8ba1\u5212\uff1a{plan}"));db.commit();db.refresh(p);return pack(p,db)

@app.post("/api/v1/projects/{pid}/modify")
async def do_modify(pid:str,body:MessageIn,db:Session=Depends(get_db)):
    p=get_project(pid,db);old=db.query(CodeVersion).filter_by(project_id=p.id,id=p.current_version_id).first()
    if not old: raise HTTPException(400,"\u8bf7\u5148\u751f\u6210\u5e94\u7528")
    try: html=await modify(body.message,old.html); html=clean_html(html)
    except AgentError as e: raise HTTPException(502,str(e))
    db.add(Conversation(project_id=p.id,role="user",content=body.message));db.flush();v=CodeVersion(project_id=p.id,number=next_version_number(db,p.id),html=html);db.add(v);db.flush();p.current_version_id=v.id;db.add(Conversation(project_id=p.id,role="assistant",content=f"\u5df2\u5b8c\u6210\u4fee\u6539\u5e76\u4fdd\u5b58\u4e3a V{v.number}\u3002"));db.commit();db.refresh(p);return pack(p,db)

@app.get("/api/v1/projects/{pid}/conversations")
def conversations(pid:str,db:Session=Depends(get_db)):
    get_project(pid,db);return [{"role":c.role,"content":c.content,"created_at":c.created_at.isoformat()} for c in db.query(Conversation).filter_by(project_id=pid).order_by(Conversation.created_at).all()]

@app.get("/api/v1/projects/{pid}/versions")
def versions(pid:str,db:Session=Depends(get_db)):
    get_project(pid,db);return [{"id":v.id,"number":v.number,"created_at":v.created_at.isoformat()} for v in db.query(CodeVersion).filter_by(project_id=pid).order_by(CodeVersion.number.desc()).all()]

@app.get("/api/v1/projects/{pid}/versions/{vid}")
def version(pid:str,vid:str,db:Session=Depends(get_db)):
    v=db.query(CodeVersion).filter_by(project_id=pid,id=vid).first()
    if not v: raise HTTPException(404,"Version not found")
    return {"id":v.id,"number":v.number,"html":v.html}
