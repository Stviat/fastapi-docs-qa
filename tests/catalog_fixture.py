"""Offline-only API metadata; never imported by the production server."""
from backend.catalog import ModelCatalog, parse_models


class FixtureCatalog(ModelCatalog):
    def __init__(self):
        super().__init__(config=lambda:('https://fixture.invalid/v1','offline-fixture-key'))
        self.snapshot()
        self.value.update(status='ready', message='offline fixture', config_id='fixture-config',models=parse_models({'data':[
            {'id':'deepseek-flash','name':'Example Complete Flash Model Name','version':'test-version','effort':{'supported_levels':['brief','thorough','exhaustive','adaptive'],'default_level':'brief'}},
            {'id':'deepseek-v4-pro','name':'Example Pro With Different Capabilities','effort':{'supported_levels':['thorough'],'default_level':'thorough'}},
            {'id':'plain-text-model','name':'Example Model Without Effort Metadata'}]}))
    def schedule(self,force=False):pass
