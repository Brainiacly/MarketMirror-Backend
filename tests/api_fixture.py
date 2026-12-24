# /tests/api_fixture.py
from fastapi.testclient import TestClient
from marketmirror.web.api import create_app
from marketmirror.database import design as schema
from sqlalchemy.dialects import mysql
from datetime import datetime

class FixtureRepo:
    def __init__(self): self.answers=[]
    def rows(self,statement,params=None):
        if params is None:return []
        k=params['key']; values={'home':300000,'home_lower':240000,'home_upper':420000,'rent':1800,'rate30':5,'rate15':4,'cpi':100,'stock':.003,'fhfa':100,'gas':3,'dollar':100,'treasury10':4,'rent_cpi':100}; return [dict(month=f'{2020+i//12}-{i%12+1:02}',value=values[k]) for i in range(25)]
    def survey(self,answer):self.answers.append(answer)
    def models(self):return []


