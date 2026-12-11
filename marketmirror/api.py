# /marketmirror/api.py
import mimetypes
import os
from .auth import bootstrap
from contextlib import asynccontextmanager
from typing import Literal
from fastapi import FastAPI,HTTPException,Request
from fastapi.responses import FileResponse,Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from urllib.parse import urlsplit
from pydantic import BaseModel,Field,ConfigDict
from .config import ROOT,database_url,live_preview
from .repository import Repository
from . import service
from .sql import read
from .admin import admin_router

class Scenario(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    city:Literal['San Diego, CA']; year:int=Field(ge=1900,le=2100); cash:float=Field(ge=0,le=100_000_000); years:int=Field(ge=1,le=50)
    start_month:int=Field(default=1,ge=1,le=12)
    duration_months:int|None=Field(default=None,ge=1,le=600)
    down_payment_override:float|None=Field(default=None,ge=0,le=100_000_000)
    years_in_home:int|None=Field(default=None,ge=1,le=50)
    price_tier:Literal['lower','middle','upper']='middle'
    loan:Literal['conventional','fha','va']='conventional'; term:Literal[15,30]=30
    closing:float|None=Field(default=None,ge=0,le=.2); selling:float|None=Field(default=None,ge=0,le=.2); tax:float|None=Field(default=None,ge=0,le=.1); maintenance:float|None=Field(default=None,ge=0,le=.1)
    insurance:float|None=Field(default=None,ge=0,le=100000); renter_insurance:float|None=Field(default=None,ge=0,le=100000)
    price_override:float|None=Field(default=None,gt=0,le=100_000_000); rent_override:float|None=Field(default=None,gt=0,le=100000); rate_override:float|None=Field(default=None,ge=0,le=30)
class Problem(BaseModel):
    model_config=ConfigDict(extra="forbid")
    category:Literal["general","calculation","data","accessibility"]="general"
    message:str=Field(min_length=1,max_length=2000)

class Feedback(BaseModel):
    model_config=ConfigDict(extra='forbid')
    answer:Literal['yes','no','partly']

def create_app(repo=None):
    @asynccontextmanager
    async def lifespan(app):
        if repo is None and os.getenv('MM_DEPLOYMENT','development').strip().lower()!='development' and os.getenv('MM_DEV_AUTH_ENABLED','false').strip().lower() in ('true','1'):
            raise RuntimeError('Development authentication is prohibited in production')
        if repo is None:
            app.state.repo=Repository.connect(database_url())
            if not live_preview():
                app.state.repo.initialize()
                bootstrap(app.state.repo,os.getenv("MM_ADMIN_PASSWORD",""))
        else: app.state.repo=repo
        yield
        if repo is None: app.state.repo.engine.dispose()
    app=FastAPI(title='Market Mirror',lifespan=lifespan)
    # Public Pages origin; loopback preview is opt-in and development-only.
    origins=[]
    origin=os.getenv('MM_PUBLIC_FRONTEND_ORIGIN','').strip()
    if origin:
        parsed=urlsplit(origin)
        if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
            raise ValueError('MM_PUBLIC_FRONTEND_ORIGIN must be an HTTPS origin without a repository path')
        origins.append(origin)
    local_origin=os.getenv('MM_LOCAL_FRONTEND_ORIGIN','').strip()
    if local_origin and os.getenv('MM_DEPLOYMENT','development').strip().lower()=='development':
        if local_origin!='http://127.0.0.1:5173':
            raise ValueError('MM_LOCAL_FRONTEND_ORIGIN must be http://127.0.0.1:5173')
        origins.append(local_origin)
    if origins:
        app.add_middleware(CORSMiddleware,allow_origins=origins,allow_credentials=False,allow_methods=['GET','POST'],allow_headers=['Content-Type'],max_age=600)
    from .rate_limit import RateLimiter
    limiter=RateLimiter(limit=60)
    @app.middleware('http')
    async def protect_public_requests(request,call_next):
        if repo is None and live_preview() and (request.url.path.startswith('/admin') or request.url.path in ('/api/problem','/api/feedback')):
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail':'Live database preview is read-only. Switch to local for administrator access or feedback.'},status_code=403,headers={'Cache-Control':'no-store'})
        if request.method=='POST' and request.url.path in {'/api/compare','/api/defaults','/api/report.pdf','/api/problem','/api/feedback'}:
            from fastapi.responses import JSONResponse
            if not limiter.allow((request.client.host if request.client else 'unknown',request.url.path)):
                return JSONResponse({'detail':'Too many requests. Please try again in a minute.'},status_code=429,headers={'Retry-After':'60','Cache-Control':'no-store'})
        response=await call_next(request)
        if request.url.path.startswith('/api/') or request.url.path.startswith('/admin'):
            response.headers['Cache-Control']='no-store'
        return response
    mimetypes.add_type('text/javascript', '.mjs', strict=True)
    mimetypes.add_type('text/javascript', '.js', strict=True)
    app.include_router(admin_router(ROOT))
    # Only private administrator assets are served by the backend; the public site is separate.
    admin_assets = ROOT / 'admin_ui' / 'assets'
    @app.get('/static/hero.png', include_in_schema=False)
    @app.get('/static/brand.png', include_in_schema=False)
    def private_brand(request: Request):
        artwork = admin_assets / request.url.path.rsplit('/', 1)[-1]
        return FileResponse(artwork if artwork.is_file() else admin_assets / 'brand.svg')

    app.mount('/static', StaticFiles(directory=admin_assets), name='admin_static')
    @app.get('/api/public/overview')
    def overview():
        from .public_api import overview
        return overview(app.state.repo)
    @app.get('/api/public/monthly')
    def monthly(year:int|None=None,source:str|None=None):
        from .data_viewer import SHORT
        from .public_api import monthly_data
        if source is not None and source not in SHORT:raise HTTPException(422,'Unknown market source')
        return monthly_data(app.state.repo,year,source)
    @app.get('/api/public/formulas')
    def formulas():
        from .calculations import FORMULAS
        return {'formulas':[{'name':name,'formula':formula,'meaning':meaning} for name,formula,meaning in FORMULAS]}
    @app.get('/api/health')
    def health():
        app.state.repo.rows(read.source_rows()); return {'status':'ok'}
    @app.get('/api/data')
    def data():
        monthly=service.comparison_month_options(app.state.repo)
        return dict(coverage=service.coverage(app.state.repo),comparison_options=service.comparison_options(app.state.repo,monthly),comparison_month_options=monthly,sources=[source for source in app.state.repo.rows(read.source_rows()) if source['key'] not in ('gas','dollar','treasury10')])
    @app.post('/api/defaults')
    def defaults(s:Scenario):
        try: return service.defaults(app.state.repo,s.city,s.year,s.term,s.price_tier,s.start_month)
        except ValueError as e: raise HTTPException(422,str(e)) from e
    @app.post('/api/compare')
    def compare(s:Scenario):
        try:
            return service.compare(app.state.repo,s)
        except ValueError as e: raise HTTPException(422,str(e)) from e
    @app.post('/api/report.pdf')
    def pdf(s:Scenario):
        from .report_pdf import render
        try: result=service.compare(app.state.repo,s)
        except ValueError as e: raise HTTPException(422,str(e)) from e
        return Response(render(result),media_type='application/pdf',headers={'Content-Disposition':'attachment; filename=MarketMirror.pdf','Cache-Control':'no-store'})
    @app.post('/api/problem',status_code=201)
    def problem(s:Problem):
        from .notify import notify
        notify(app.state.repo,'problem',s.category+': '+s.message,email_body='A new problem report is available in the admin Alerts section.')
        return {'saved':True}
    @app.post('/api/feedback',status_code=201)
    def feedback(s:Feedback): app.state.repo.survey(s.answer); return {'saved':True}
    return app

app=create_app()
