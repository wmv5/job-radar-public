# Job Radar
Every morning on the Mac Mini: finds new "AI automation for a business" jobs (the ARI Business Technology & AI role, at any company),
has Claude rate each against `profile.md`, texts the matches on Telegram, and updates the Obsidian note
`Projects/Job Radar/AI Automation Jobs.md`.
- Sources (free, no logins): LinkedIn public listings (4 searches a day, rotating), Workable, Working Nomads, YC startups, HN Who is hiring, Remotive, RemoteOK, Himalayas, Jobicy.
- Not covered: Handshake (needs login), Indeed (blocks bots).
- Change what counts as a match: edit `profile.md`. Test locally: `python3 radar.py --dry` (saves and sends nothing).
- Runs from `computer-setup/mini/jobs/job-radar.sh` (`com.wendell.job-radar`, daily 7:00).
