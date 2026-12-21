from typing import Optional

from pydantic import BaseModel, RootModel

from .location_model import LocationDetailsModel

class JobModel(BaseModel):    
    url:str
    source_site:Optional[str] = None
    title:str
    company:str
    location:Optional[str]
    date_posted:Optional[str] = None
    description:Optional[str] = None
    # Real location read from the posting by location_enrichment (None until enriched)
    location_details:Optional[LocationDetailsModel] = None
    
class Jobs(RootModel[list[JobModel]]):
    pass