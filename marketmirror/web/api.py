# /marketmirror/web/api.py
import mimetypes
import os
from marketmirror.security.auth import bootstrap
from contextlib import asynccontextmanager
from typing import Literal
from fastapi.responses import JSONResponse
from fastapi import FastAPI,HTTPException,Request
from fastapi.responses import FileResponse,Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from urllib.parse import urlsplit
from pydantic import BaseModel,Field,ConfigDict, field_validator
from marketmirror.core.config import ROOT,database_url,live_preview
from marketmirror.database.repository import Repository
from marketmirror.finance import comparison as service, loan_terms
from marketmirror.database import read
from marketmirror.admin.router import admin_router

class Scenario(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    city:Literal['San Diego, CA']; year:int=Field(ge=1900,le=2100); cash:float=Field(gt=0,le=100_000_000); years:int=Field(ge=1,le=50)
    start_month:int=Field(default=1,ge=1,le=12)
    duration_months:int|None=Field(default=None,ge=1,le=600)
    years_in_home:int|None=Field(default=None,ge=1,le=50)
    price_tier:Literal['lower','middle','upper']='middle'
    loan:Literal['conventional','fha','va']='conventional'; term:int=Field(default=30,ge=10,le=30)
    closing:float|None=Field(default=None,ge=0,le=.2); selling:float|None=Field(default=None,ge=0,le=.2); tax:float|None=Field(default=None,ge=0,le=.1); maintenance:float|None=Field(default=None,ge=0,le=.1)
    insurance:float|None=Field(default=None,ge=0,le=100000); renter_insurance:float|None=Field(default=None,ge=0,le=100000)
    price_override:float|None=Field(default=None,gt=0,le=100_000_000); rent_override:float|None=Field(default=None,gt=0,le=100000); rate_override:float|None=Field(default=None,ge=0,le=30)
    monthly_budget:float|None=Field(default=None,gt=0,le=10_000_000); budget_growth:float|None=Field(default=None,ge=-20,le=50)

    @field_validator('*', mode='before')
    @classmethod
    def no_true_false_for_numbers(cls, value, info):
        # True or False is never a number of dollars, years or percent.
        if isinstance(value, bool):
            raise ValueError(f'{info.field_name} must be a number')
        return value

    @field_validator('term')
    @classmethod
    def five_year_steps(cls, value):
        # Loan terms are 10, 15, 20, 25 or 30 years (the loan_terms table).
        if value % 5:
            raise ValueError('term must be 10, 15, 20, 25 or 30 years')
        return value
class Problem(BaseModel):
    model_config=ConfigDict(extra="forbid")
    category:Literal["general","calculation","data","accessibility"]="general"
    message:str=Field(min_length=1,max_length=2000)

class Feedback(BaseModel):
    model_config=ConfigDict(extra='forbid')
    answer:Literal['yes','no','partly']

def create_app(repo=None, admin=True):
    """admin=False builds the public API alone (no Admin pages or jobs), so several copies can serve visitors side by side (NFR-PA-06)."""
    @asynccontextmanager
    async def lifespan(app):
        if repo is None:
            app.state.repo=Repository.connect(database_url())
            if admin and not live_preview():
                app.state.repo.initialize()
                bootstrap(app.state.repo,os.getenv("MM_ADMIN_PASSWORD",""))
        else: app.state.repo=repo
        from marketmirror.web import public_api
        from datetime import datetime, timezone
        public_api.STARTED=datetime.now(timezone.utc)
        if admin and getattr(app.state,'admin',None) is not None:
            # Only the admin website that is actually serving carries on saved jobs and answers the save-and-restart command.
            # The visitor processes import this module too (it also builds this app), and must never do either.
            app.state.admin.repo=app.state.repo
            app.state.admin.start_background()
        if not admin:
            # Each visitor process reads the published data once at start, so the first comparisons are as quick as the rest.
            import threading
            threading.Thread(target=service.warm,args=(app.state.repo,),name='warm-comparisons',daemon=True).start()
        yield
        # Shutting down: waiting training and testing jobs are dropped rather than started by a stopping app.
        admin_context=getattr(app.state,'admin',None)
        if admin_context is not None: admin_context.close()
        if repo is None: app.state.repo.engine.dispose()
    app=FastAPI(title='Market Mirror',lifespan=lifespan)
    from fastapi.exceptions import RequestValidationError
    @app.exception_handler(RequestValidationError)
    async def readable_validation_error(request,exc):
        # A body that is not valid text (raw bytes) used to crash the standard 422 reply; the offending input is now shown as a short, safe string.
        from fastapi.responses import JSONResponse
        def safe(v):
            if isinstance(v,(bytes,bytearray)):return v[:60].decode('utf-8','replace')
            if isinstance(v,dict):return {str(k):safe(x) for k,x in v.items()}
            if isinstance(v,(list,tuple)):return [safe(x) for x in v]
            return v if isinstance(v,(str,int,float,bool,type(None))) else str(v)[:200]
        return JSONResponse({'detail':[{k:safe(e.get(k)) for k in ('loc','msg','type','input') if k in e} for e in exc.errors()]},status_code=422,headers={'Cache-Control':'no-store'})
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
    from marketmirror.web.rate_limit import RateLimiter
    limiter=RateLimiter(limit=60)
    @app.middleware('http')
    async def protect_public_requests(request,call_next):
        if repo is None and live_preview() and (request.url.path.startswith('/admin') or request.url.path in ('/api/problem','/api/feedback')):
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail':'Live database preview is read-only. Switch to local for administrator access or feedback.'},status_code=403,headers={'Cache-Control':'no-store'})
        if request.url.path in {'/api/basic/seen'} or (request.method=='POST' and request.url.path in {'/api/compare','/api/cash-check','/api/defaults','/api/report.pdf','/api/problem','/api/feedback','/api/basic/compare'}):
            from fastapi.responses import JSONResponse
            if not limiter.allow((request.client.host if request.client else 'unknown',request.url.path)):
                return JSONResponse({'detail':'Too many requests. Please try again in a minute.'},status_code=429,headers={'Retry-After':'60','Cache-Control':'no-store'})
        try:
            response=await call_next(request)
        except Exception as exc:
            # A public request that fails inside the server still gets a readable reply, so the site can say what happened instead of reporting an outage.
            if not request.url.path.startswith('/api/'):raise
            import logging
            logging.getLogger('marketmirror').exception('Public request failed: %s',request.url.path)
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail':'Market Mirror could not finish that request. Please try again in a minute.'},status_code=500,headers={'Cache-Control':'no-store'})
        if request.url.path.startswith('/api/') or request.url.path.startswith('/admin'):
            response.headers['Cache-Control']='no-store'
        return response
    # Added last so it wraps everything above: every reply to the public site, including "too many requests" and server errors, carries the
    # cross-site header. Without it the browser hides the reply and the site cannot tell a busy or failing request from a server that is down.
    if origins:
        app.add_middleware(CORSMiddleware,allow_origins=origins,allow_credentials=False,allow_methods=['GET','POST'],allow_headers=['Content-Type'],max_age=600)
    if admin:
        # Outermost: the admin page on GitHub Pages reaches the admin through this (report section 3.3.4.1; web/admin_shell.py).
        from marketmirror.web.admin_shell import AdminShell
        app.add_middleware(AdminShell)
    from starlette.exceptions import HTTPException as StarletteHTTPException
    from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
    from fastapi.exception_handlers import http_exception_handler
    from html import escape
    @app.exception_handler(StarletteHTTPException)
    async def admin_errors(request,exc):
        # Administrator forms show a readable page; the public API keeps JSON errors.
        if not request.url.path.startswith('/admin'):return await http_exception_handler(request,exc)
        if exc.status_code==401 and request.method=='GET':return RedirectResponse('/admin/login',303)
        # Go back returns to the admin page the request came from (as a path, so the Pages admin page can follow it).
        referer,base=request.headers.get('referer',''),str(request.base_url).rstrip('/')
        back=referer[len(base):] if referer.startswith(base+'/admin') else '/admin'
        ctx=getattr(request.app.state,'admin',None)
        if ctx is None:
            body=f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Not completed | Market Mirror Admin</title><link rel="stylesheet" href="/static/css/admin.css?v=66"></head><body><main><section class="panel error"><h1>Not completed</h1><p>{escape(str(exc.detail))}</p><p><a href="{escape(back)}">Go back</a></p></section></main></body></html>'
            return HTMLResponse(body,status_code=exc.status_code,headers={'Cache-Control':'no-store'})
        # The same frame as every admin page: top bar, menu when signed in, and the footer.
        from marketmirror.admin import ui as admin_ui
        try:row=ctx.session(request)
        except Exception:row=None
        body=admin_ui.card('Not completed',f'<p>{escape(str(exc.detail))}</p>'+admin_ui.actions(f'<a class="btn btn-primary" href="{escape(back)}">Go back</a>'),'not-completed')
        return ctx.page('Not completed',body,row,status=exc.status_code)
    mimetypes.add_type('text/javascript', '.mjs', strict=True)
    mimetypes.add_type('text/javascript', '.js', strict=True)
    if admin:
        router = admin_router(ROOT)
        app.include_router(router)
        app.state.admin = router.context
        # Only private administrator assets are served by the backend; the public site is separate.
        admin_assets = ROOT / 'admin_ui' / 'assets'
        app.mount('/static', StaticFiles(directory=admin_assets), name='admin_static')
    @app.get('/api/public/view')
    def public_view(image: int | None = None):
        # A custom picture chosen in Settings > Site layout (?image=N). It rides on this address, which the proxy already lets through.
        # The original pictures are part of the public site itself.
        if image is not None:
            from fastapi import HTTPException
            from fastapi.responses import Response
            from marketmirror.web import page_items
            found = page_items.picture(app.state.repo, image)
            if not found:
                raise HTTPException(404, 'Picture not found')
            return Response(found['data'], media_type=found['mime_type'], headers={'Cache-Control': 'public, max-age=86400', 'ETag': found['sha256'],
                                                                                    'X-Content-Type-Options': 'nosniff', 'Content-Security-Policy': "default-src 'none'"})
        # Classic view (set in Settings): the public site looks as described in the report.
        from marketmirror.operations import automation
        view = (automation.load(app.state.repo, 'site_view') or {}).get('view', 'modern')
        # The Sidebar view puts the links in a left sidebar; the other three views never do.
        from marketmirror.web import site_layout
        # Scheduled maintenance rides along, so every public page can show the current notice without another request.
        from marketmirror.operations.notices import upcoming
        from marketmirror.web import page_items
        try:
            items = page_items.public(app.state.repo)
        except Exception:
            items = {}
        layout = site_layout.load(app.state.repo)
        view = site_layout.view_of(view, layout)
        from marketmirror.web import chart_colors
        try:
            colors = chart_colors.public(app.state.repo)
        except Exception:
            colors = {}
        return {'view': view, 'layout': dict(layout, beta=view == 'sidebar'), 'maintenance': upcoming(app.state.repo),
                'items': items, 'chart_colors': colors}

    @app.get('/api/public/overview')
    def overview():
        from marketmirror.web.public_api import overview
        return overview(app.state.repo)
    @app.get('/api/public/status')
    def public_status(part: str = ''):
        # part=checks: the Data and checks page (same address, so the proxy allowlist does not change).
        from marketmirror.web.public_api import status, checks
        if part == 'checks':
            return JSONResponse(checks(app.state.repo), headers={'Cache-Control': 'no-store'})
        return JSONResponse(status(app.state.repo), headers={'Cache-Control': 'no-store'})
    @app.get('/api/health')
    def health():
        app.state.repo.rows(read.source_rows()); return {'status':'ok'}
    @app.get('/api/data')
    def data():
        monthly=service.comparison_month_options(app.state.repo)
        from marketmirror.operations.notices import upcoming
        # data_start, data_end and years drive the Comparison Inputs screen: starting years from the first month the market data supports to the end of the 10-year forecast (FR-MISS-02).
        span=service.availability(monthly)
        return dict(maintenance=upcoming(app.state.repo),cities=list(service.CITIES),loan_terms=loan_terms.offered(app.state.repo),data_start=span['data_start'],data_end=span['data_end'],years=span['years'],**service.verified_range(app.state.repo),
                    coverage=service.coverage(app.state.repo),comparison_options=service.comparison_options(app.state.repo,monthly),comparison_month_options=monthly,minimum_cash=service.minimum_cash_lookup(app.state.repo),low_cash_margin=__import__('marketmirror.finance.calc_settings',fromlist=['value']).value('low_cash_margin'),
                    sources=[source for source in app.state.repo.rows(read.source_rows()) if source['key'] in service.SOURCE_KEYS])
    @app.post('/api/defaults')
    def defaults(s:Scenario):
        try:
            loan_terms.check(app.state.repo,s.term)
            return service.defaults(app.state.repo,s.city,s.year,s.term,s.price_tier,s.start_month)
        except ValueError as e: raise HTTPException(422,str(e)) from e
    @app.post('/api/cash-check')
    def cash_check(s:Scenario):
        # FR-CALC-05: shown before the comparison runs; the user may continue past a warning.
        try:
            loan_terms.check(app.state.repo,s.term)
            return service.cash_check_scenario(app.state.repo,s)
        except ValueError as e: raise HTTPException(422,str(e)) from e
    @app.post('/api/compare')
    def compare(s:Scenario):
        try:
            loan_terms.check(app.state.repo,s.term)
            # Coverage Limitation (Figure 21): a period past the available data is answered with the range that is available, so the Review Assumptions screen can explain it.
            limited=service.coverage_limit(app.state.repo,s)
            if limited:return limited
            result=service.compare(app.state.repo,s)
        except ValueError as e: raise HTTPException(422,str(e)) from e
        # NFR-PA-01 and NFR-PA-06: a comparison is a large plain dictionary, so it is written out directly instead of being walked
        # value by value first; anything that is not plain JSON still goes through the usual encoder.
        import json as _json
        from fastapi.encoders import jsonable_encoder
        return Response(_json.dumps(result,allow_nan=False,separators=(',',':'),default=jsonable_encoder),media_type='application/json')
    @app.post('/api/report.pdf')
    def pdf(s:Scenario):
        from marketmirror.web.report_pdf import render
        try:
            loan_terms.check(app.state.repo,s.term)
            result=service.compare(app.state.repo,s)
        except ValueError as e: raise HTTPException(422,str(e)) from e
        return Response(render(result),media_type='application/pdf',headers={'Content-Disposition':'attachment; filename=MarketMirror.pdf','Cache-Control':'no-store'})
    @app.get('/api/basic/compare')
    def basic_form():
        from marketmirror.web import basic
        from marketmirror.admin.ui import public_site
        monthly=service.comparison_month_options(app.state.repo);span=service.availability(monthly)
        return basic.page('Compare buying and renting',basic.form(span,loan_terms.offered(app.state.repo)),public_site())
    @app.post('/api/basic/compare')
    async def basic_compare(request:Request):
        from marketmirror.web import basic
        from marketmirror.admin.ui import public_site
        from pydantic import ValidationError
        raw=await request.body()
        monthly=service.comparison_month_options(app.state.repo);span=service.availability(monthly);terms=loan_terms.offered(app.state.repo)
        values=basic.read_form(raw[:8192])
        try:
            s=Scenario(**values)
            loan_terms.check(app.state.repo,s.term)
            limited=service.coverage_limit(app.state.repo,s)
            if limited:
                raise ValueError(f"There is not enough data for that period. The data covers {limited['data_start']} to {limited['data_end']}; choose an earlier year or fewer years.")
            check=service.cash_check_scenario(app.state.repo,s)
            if check.get('blocked'):raise ValueError(check['blocked'])
            result=service.compare(app.state.repo,s)
        except ValidationError as e:
            names={'year':'Starting year','cash':'Total available cash','years':'Years to compare','term':'Loan term','loan':'Loan type','price_tier':'Home price level','city':'City'}
            problems=[f"{names.get(str(err['loc'][-1]),str(err['loc'][-1]))}: {err['msg'].replace('Input should be','should be')}" for err in e.errors()]
            return basic.page('Compare buying and renting',basic.form(span,terms,values,problems),public_site(),status=422)
        except ValueError as e:
            return basic.page('Compare buying and renting',basic.form(span,terms,values,[str(e)]),public_site(),status=422)
        app.state.repo.event('fallback',basic.REASONS['basic-used'],source='public')
        return basic.page('Results',basic.results(result,check,public_site())+'<h2>Run another</h2>'+basic.form(span,terms,values),public_site())
    @app.get('/api/basic/seen')
    def basic_seen(reason:str='',page:str=''):
        from marketmirror.web import basic
        if reason in basic.REASONS and reason!='basic-used' and page in basic.PAGES:
            app.state.repo.event('fallback',f'{basic.REASONS[reason]} on the {page} page; the visitor was offered the basic comparison',source='public')
        return Response(basic.PIXEL,media_type='image/gif',headers={'Cache-Control':'no-store'})
    @app.post('/api/problem',status_code=201)
    def problem(s:Problem):
        from marketmirror.operations.notify import notify
        from marketmirror.admin.pages.messages import record, alert_text
        ident=notify(app.state.repo,'problem',alert_text(s.category),email_body='A new problem report is waiting in Admin > Messages.')
        record(app.state.repo,s.category,s.message,ident)
        return {'saved':True}
    @app.post('/api/feedback',status_code=201)
    def feedback(s:Feedback): app.state.repo.survey(s.answer); return {'saved':True}
    return app

app=create_app()
# The public API alone, for the visitor processes start.py runs beside the main one (MM_PUBLIC_WORKERS).
public_app=create_app(admin=False)
