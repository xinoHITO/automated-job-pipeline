import asyncio

import typer
app = typer.Typer(help="Config-driven job discovery pipeline")

@app.command()
def run(
    write_cover_letters: bool = typer.Option(False, "--write-cover","-w", help="Write cover letters for each job that passed screening"),    
    max_days: int = typer.Option(15,"--max-days","-d", help="Ignore postings older than N days"),
    hiring_profile: str = typer.Option("test","--profile","-p", help="Which profile to use a filter"),
    send_notification: bool = typer.Option(False,"--notification","-n", help="Wether to send a discord notification when pipeline ends"),
):
    from . import JobBot
    asyncio.run(
        JobBot.run_profile(max_days,hiring_profile,write_cover_letters,send_notification)
    ) 

@app.command()
def export(
    max_days: int = typer.Option(15,"--max-days","-d", help="Ignore postings older than N days"),
    send_notification: bool = typer.Option(False,"--notification","-n", help="Wether to send a discord notification when pipeline ends")
):
    from . import JobBot
    asyncio.run(
        JobBot.export_jobs(max_days,send_notification)
    )


@app.command()
def scrape(
    max_days: int = typer.Option(15,"--max-days","-d", help="Ignore postings older than N days"),    
    profiling: bool = typer.Option(False,"--profiling","-e", help="Wether to profile the app"),
    send_notification: bool = typer.Option(False,"--notification","-n", help="Wether to send a discord notification when scraping ends"),
    enrich_location: bool = typer.Option(True,"--enrich-location/--no-enrich-location", help="Use Gemini to read each new job's real location after scraping"),
):
    from . import JobBot
    if profiling:
        from . import profiler
        profiler.start_profiling()
        try:
            asyncio.run(
                JobBot.scrape(max_days,send_notification,enrich_location)
            )
        finally:
            profiler.end_profiling()
    else:
        asyncio.run(
            JobBot.scrape(max_days,send_notification,enrich_location)
        )        

@app.command()
def scrape_and_run(
    write_cover_letters: bool = typer.Option(False, "--write-cover","-w", help="Write cover letters for each job that passed screening"),    
    max_days: int = typer.Option(15,"--max-days","-d", help="Ignore postings older than N days"),
    profiling: bool = typer.Option(False,"--profiling","-e", help="Wether to profile the app"),
    hiring_profile: str = typer.Option("test","--profile","-p", help="Which profile to use a filter"),
    send_notification: bool = typer.Option(False,"--notification","-n", help="Wether to send a discord notification when pipeline ends"),
    enrich_location: bool = typer.Option(True,"--enrich-location/--no-enrich-location", help="Use Gemini to read each new job's real location after scraping"),
):
    async def scrape_and_run():
        from . import JobBot
        await JobBot.scrape(max_days,send_notification,enrich_location)
        await JobBot.run_profile(max_days,hiring_profile,write_cover_letters,send_notification)

    if profiling:
        from . import profiler
        profiler.start_profiling()
        try:
            asyncio.run(
                scrape_and_run()
            )
        finally:
            profiler.end_profiling()
    else:
        asyncio.run(
            scrape_and_run()
        )    
    
   
@app.command()
def scrape_and_export(    
    max_days: int = typer.Option(15,"--max-days","-d", help="Ignore postings older than N days"),
    profiling: bool = typer.Option(False,"--profiling","-e", help="Wether to profile the app"),
    send_notification: bool = typer.Option(False,"--notification","-n", help="Wether to send a discord notification when pipeline ends"),
    enrich_location: bool = typer.Option(True,"--enrich-location/--no-enrich-location", help="Use Gemini to read each new job's real location after scraping"),
):
    async def scrape_and_run():
        from . import JobBot
        await JobBot.scrape(max_days,send_notification,enrich_location)
        await JobBot.export_jobs(max_days,send_notification)

    if profiling:
        from . import profiler
        profiler.start_profiling()
        try:
            asyncio.run(
                scrape_and_run()
            )
        finally:
            profiler.end_profiling()
    else:
        asyncio.run(
            scrape_and_run()
        )    
    
     

@app.command()
def enrich_locations(
    max_days: int = typer.Option(15,"--max-days","-d", help="Only jobs posted in the last N days"),
    max_jobs: int = typer.Option(-1,"--max-jobs","-m", help="Stop after N jobs (-1 = all)"),
):
    """Run only the Gemini location step on jobs already in the DB that don't have it yet."""
    from . import db, location_enrichment
    db.create_job_table()
    location_enrichment.enrich_pending_jobs(max_days, max_jobs if max_jobs >= 0 else None)

@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8080, "--port"),
    enable_reload: bool = typer.Option(False, "--reload"),
):
    import uvicorn
    uvicorn.run("api:app", host=host, port=port, reload=enable_reload)

if __name__ == "__main__":
    app(args=["run","-d","10"])
    #app(args=["run","--write-cover","--max-days","10"])
    #app(args=["run","-w","-d","10"])