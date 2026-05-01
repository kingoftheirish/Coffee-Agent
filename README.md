# Coffee Agent

This Python script keeps your coffee bag history in a Google Sheet called
`Coffee Agent`, updates brews remaining every morning at 8:00 a.m., and sends a
Pushover notification when your current bag drops to 7 brews or fewer.

## What It Does

The script uses one worksheet named `Bags` with these columns:

`Bag Size`, `Start Date`, `Brews Per Day`, `Brews Remaining`, `Roaster`,
`Flavor Profile`, `Price`, `Order Link`.

Each new bag is appended as a new row. That means the sheet doubles as your
historical log, and the most recent row is treated as the current active bag.

## Install

```bash
python3 -m pip install -r requirements.txt
```

## Google Sheets Setup

1. Create a Google Sheet named `Coffee Agent`.
2. Create a Google Cloud service account with Google Sheets API access.
3. Download the service account JSON key.
4. Share the `Coffee Agent` sheet with the service account email address.
5. Save the JSON key as `google-service-account.json` in this folder, or point
   `GOOGLE_SERVICE_ACCOUNT_FILE` to its location.

The script creates the `Bags` worksheet and headers automatically if needed.

## Pushover Setup

Create a Pushover application, then set these environment variables:

```bash
export PUSHOVER_APP_TOKEN="your_pushover_app_token"
export PUSHOVER_USER_KEY="your_pushover_user_key"
```

Optional:

```bash
export PUSHOVER_DEVICE="your_device_name"
export COFFEE_DISCOVERY_PROMPT="Coffee discovery agent: recommend my next bag using my Coffee Agent sheet history."
```

## Commands

Add a new bag:

```bash
python3 coffee_agent.py new-bag "New bag, 350 grams, Roaster Name, chocolate and citrus, 12.50, https://example.com/order"
```

The script records today's date as `Start Date`, calculates total brews using
`14g` per brew, sets `Brews Per Day` to `1`, and starts `Brews Remaining` from
the bag size.

Check now:

```bash
python3 coffee_agent.py check
```

Test the notification text without sending:

```bash
python3 coffee_agent.py check --dry-run
```

Print your historical log:

```bash
python3 coffee_agent.py history
```

Start the daily scheduler:

```bash
python3 coffee_agent.py schedule
```

By default, `schedule` checks every day at `8:00 a.m.` in `Europe/London`.
The scheduler needs to keep running on a machine that is awake.

## How The Script Works

`open_worksheet()` connects to Google Sheets using the service account JSON,
opens the spreadsheet named `Coffee Agent`, creates the `Bags` worksheet if it
does not exist, and makes sure the required headers are present.

`update_brews_remaining()` reads every logged bag, calculates remaining brews
from `Start Date`, `Brews Per Day`, and `14g` per brew, then writes the latest
number back into the `Brews Remaining` column.

`check_coffee()` runs the daily logic. It updates the sheet, looks at the most
recent bag, and sends a Pushover reminder when that bag has `7` or fewer brews
left.

`add_new_bag()` handles your manual input. It understands text like
`New bag, three hundred and fifty grams, roaster name, flavor profile, price,
order link`, appends a fresh row to the sheet, and starts the count from today.

`run_scheduler()` uses APScheduler to keep the script alive and run
`check_coffee()` every morning at 8:00 a.m.
