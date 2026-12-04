# Spam Call Tracker

A phone-friendly web app that tracks spam calls and turns them against the people making them.

- **Log spam calls** in seconds, or **hand them to an AI answerer**: an AI persona ("Doris", a chatty 74-year-old) on its own phone number keeps the caller talking, gets their company name, address, website, callback number and agent name, and wastes their time. The recording and transcript land in your log automatically.
- **Repeat offenders**: calls grouped by the company behind them, across spoofed numbers.
- **Lawsuits**: a per-company estimate of TCPA damages ($500 to $1,500 per violation), a checklist of what the case needs, a generated demand letter, and a printable call log for small claims court. Not legal advice.
- **Reports**: ready-to-paste details for reportfraud.ftc.gov and consumercomplaints.fcc.gov, tracked per call.
- **Waste their time**: links to Jolly Roger Telephone, RoboKiller and donotcall.gov.

## How the AI answerer works

The AI runs on [Vapi](https://vapi.ai). On an iPhone: answer the spam call, tap **Add Call**, call your AI's number, tap **Merge Calls**, and hang up. Open the app afterward and the call is there.

## Running it

Built as an app for an Imbue Studio workspace (`system/apps/spam_calls/`, started by `system/supervisord.conf.d/spam-calls.conf`). It needs a connection to `api.vapi.ai` carrying your Vapi Private Key as a Bearer token; then use **Set up my AI line** in the AI answerer tab. Vapi bills per minute of AI call time after its free credit.

All data (calls, recordings, settings) is stored under `data/.apps/spam-calls/` in the workspace and is not part of this repository.
