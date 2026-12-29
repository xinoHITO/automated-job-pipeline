import asyncio
import os
import json
from colorama import Fore, Style
from datetime import datetime

from . import notion as notion
from . import webscraper as webscraper
from . import coverletterwriter as coverletterwriter
from . import globals
from . import debug
from . import filtering
from . import notification
from . import location_enrichment
from .hiring_profile import HiringProfileModel,load_profile
from .debug import log
from .job_model import JobModel
#from .db import create_job_table, get_jobs, insert_jobs
from . import db

async def run_profile(days_since_job_posted: int,
         profile_name:str,
         write_cover_letter:bool,
         send_notification:bool = False
         ):
    temp_folder_path = f"{globals.base_dir}/temp/"
    os.makedirs(temp_folder_path,exist_ok=True)

    debug.clean_output_folder()

    profile:HiringProfileModel = None
    try:
        profile = load_profile(profile_name)
    except Exception as e:
        log(f"ERROR when loading profile:{profile_name}")
    if profile is None:
        raise Exception

    log("===== JOB BOT PIPELINE STARTING =====",True)
    log(f"hiring_profile:{profile.name} | max_days:{days_since_job_posted} | write_cover_letter:{write_cover_letter}")    

    all_found_jobs = db.get_jobs(days_since_job_posted)
    
    matched_results = []
    
    for idx, (job) in enumerate(all_found_jobs):
        log(f"\n[{idx+1}/{len(all_found_jobs)}] Processing: {job.title}...")
        
        # STEP 1: Fast Screening Pass (No cover letter generation)
        #log(f" └──> Running screening check using {FAST_FILTER_MODEL}...")
        #rules_cfg = filtering.load_scoring_rules()
        #filter_check = filtering.run_quick_filter(FAST_FILTER_MODEL, job,rules_cfg)      
         
        filter_check = filtering.run_hiring_rules(profile.hiring_rules,job.title,job.description,job.location,job.location_details)
        
        if filter_check["match_status"] == "MATCH":
            log(Fore.GREEN +f" └──> [PASSED] Score:{filter_check['total_score']} Reason: {filter_check['reason']} " +Style.RESET_ALL)
            log(f" └──> Url:{job.url}")
            cover_letter = "None"
            try:
                if write_cover_letter:
                    # STEP 2: Deep synthesis pass (Triggered only on confirmed match status)
                    log(f" └──> Writing cover letter synthesis...")
                    cover_letter = coverletterwriter.generate_cover_letter( profile.data_files,
                                                                            job.description,
                                                                            profile.cover_letter_template)
                    log(" └──> [SUCCESS] Tailored cover letter written and saved."+Style.RESET_ALL)
            except Exception as e:
                log(f"{Fore.YELLOW}└──> [WARNING] Cover letter writer failed but job will be added{Style.RESET_ALL} - {e}")
                cover_letter = "None"
            
            matched_results.append({
                "date_posted": job.date_posted,
                "date_found": datetime.now().strftime("%d-%m-%Y"),
                "job_title": job.title,
                "company": job.company,
                "location": job.location,
                # What the posting body really says about location (from location_enrichment)
                "location_details": job.location_details.summary if job.location_details else None,
                "link": job.url,
                "match_reason": filter_check['reason'],                
                "total_score": filter_check['total_score'],
                "generated_cover_letter": cover_letter
            })
        else:
            log(Fore.RED + f" └──> [REJECTED] Score:{filter_check['total_score']} Reason: {filter_check['reason']}"+Style.RESET_ALL)
            log(f" └──> Url:{job.url}")

        await asyncio.sleep(0.1)

    # Save output to project disk
    output_filename = f"{profile.get_profile_folder_path()}/job_matches.json"
    with open(output_filename, "w", encoding="utf-8") as f:
        json.dump(matched_results, f, indent=2, ensure_ascii=False)

    rows_added_in_notion = notion.update_notion_database_with_file(output_filename)
    log(f"\n===== RUN COMPLETE =====\n Saved {len(matched_results)} matches to '{output_filename}'")

    if send_notification:
        notification.send_profile_run_notification(profile, rows_added_in_notion)

    return matched_results

async def export_jobs(days_since_job_posted: int, send_notification:bool = False):
    log("===== JOB BOT EXPORT STARTING =====",True)
    log(f"max_days:{days_since_job_posted}")
    all_found_jobs = db.get_jobs(days_since_job_posted)
    json_str = json.dumps([job.model_dump() for job in all_found_jobs],indent=2,ensure_ascii=False)
    # Save output to project disk
    with open(globals.SCRAPED_JOBS_PATH, "w", encoding="utf-8") as f:
        f.write(json_str)
    log(f"\n===== EXPORT COMPLETE =====\n Exported {Fore.GREEN}{len(all_found_jobs)}{Style.RESET_ALL} jobs to '{globals.SCRAPED_JOBS_PATH}'")

    if send_notification:
        file_paths = []
        file_paths.append(globals.SCRAPED_JOBS_PATH)
        notification.send_export_notification(file_paths, len(all_found_jobs))


async def scrape(days_since_job_posted:int, send_notification:bool = False, enrich_location:bool = True):
    debug.clean_output_folder()

    db.create_job_table()

    temp_folder_path = f"{globals.base_dir}/temp/"
    os.makedirs(temp_folder_path,exist_ok=True)

    log("===== JOB BOT SCRAPING PIPELINE STARTING =====",True)
    log(f"max_days:{days_since_job_posted}")

    scraping_rules = webscraper.load_scraping_rules()
    all_found_jobs_dict = await webscraper.scrape_all_job_sites(scraping_rules,days_since_job_posted)
    all_found_jobs:list[JobModel] = list(all_found_jobs_dict.values())
    db.insert_jobs(all_found_jobs)

    # Read each new posting with Gemini to find where the job can really be done from
    if enrich_location:
        try:
            enriched_jobs = location_enrichment.enrich_pending_jobs(days_since_job_posted)        
            if enriched_jobs is not None and len(enriched_jobs) > 0:
                all_found_jobs = enriched_jobs
        except Exception as e:
            log(f"{Fore.YELLOW}[WARNING] Location enrichment failed, jobs keep their card location{Style.RESET_ALL} - {e}")

    json_str = json.dumps([job.model_dump() for job in all_found_jobs],indent=2,ensure_ascii=False)
    # Save output to project disk
    with open(globals.SCRAPED_JOBS_PATH, "w", encoding="utf-8") as f:
        f.write(json_str)
    log(f"\n===== SCRAPE COMPLETE =====\n Scraped {Fore.GREEN}{len(all_found_jobs)}{Style.RESET_ALL} jobs to '{globals.SCRAPED_JOBS_PATH}'")

    if send_notification:
        file_paths = []
        file_paths.append(f"{globals.base_dir}/output/job_bot.log")
        file_paths.append(globals.SCRAPED_JOBS_PATH)
        notification.send_scrape_notification(file_paths, len(all_found_jobs))