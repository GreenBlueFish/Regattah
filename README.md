# Regattah

A small hub for a Raspberry Pi that runs little apps and shows them on wall screens.

- **Balance**: what your money is worth now. You type in deposits, withdrawals and interest rate changes with their dates, and it compounds on the 1st of every month, on the month-end balance. It also shows the effective annual rate for each year.
- **Portfolio**: what you've really invested, beside a pretend set for trying ideas out. Works with stocks and funds priced in Canadian or US dollars, and counts dividends, splits and the exchange rate.
- **Stocks**: the stocks, index funds and indexes you follow, and a list each weekday at 7:30 am of the ones that did something unusual.
- **Metals**: copper and aluminum prices for North America, Europe, China and South America, updated five times each weekday.
- **Energy**: oil (including Western Canadian Select, monthly), natural gas and wholesale gasoline for North America and Europe.
- **Inflation**: Canadian and US consumer price inflation, with core rates and a month-by-month table.
- **Screens**: pages to leave open on a tablet or laptop, like `/screen/ipad` and `/screen/yoga`.

## Install

On the Pi, or on any Debian-based Linux such as Parrot:

```
git clone https://github.com/GreenBlueFish/Regattah.git ~/regattah-hub
cd ~/regattah-hub
./install.sh
```

It asks you to choose a password, starts the hub on boot, and prints the addresses to open. It uses port 8090. To use another, run `HUB_PORT=8091 ./install.sh`.

Then check that the live price sources answer:

```
venv/bin/python scripts/check.py
```

To update later: `git pull && ./install.sh`. Your data and password stay.

## Reach it from anywhere with Tailscale

On the Pi:

```
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
tailscale ip -4
```

Install Tailscale on your phone, log in to the same account, and open `http://<that address>:8090`. Nothing changes on the router and no ports are opened. Don't use Tailscale Funnel, which would put the hub on the public internet.

## Wall screens

Open the screen's address and log in once. Choose its cards on the Screens page.

**Linux laptop:** run this from a copy of this repo on the laptop. It opens the screen full-screen, now and at every login.

```
scripts/kiosk.sh --autostart http://<pi address>:8090/screen/yoga
```

Also turn off screen blanking and lid-close sleep in the desktop's power settings.

**iPad:** open the address in Safari, then Share, Add to Home Screen. Set Auto-Lock to Never.

## Add an app

Copy `apps/_template` to `apps/<name>`, change it, and run `sudo systemctl restart regattah-hub`. The new app gets a tile, a card and its own database. If it has a mistake in it, the home page says so and the other apps keep running.

## Good to know

- **Password:** change it with `venv/bin/python -m hub.auth`. That logs every device out.
- **Encryption:** on your Wi-Fi the hub is plain HTTP, so don't reuse a password from somewhere else. Over Tailscale the connection is encrypted.
- **Data:** everything is in `data/`, which git ignores. Copies go to `data/backups/` each night and are kept for 14 days. They are on the same SD card, so copy that folder to another machine now and then.
- **Stock prices** come from Yahoo's free feed, which isn't an official service and can stop working. The source is in one file, `hub/prices.py`.
- **Metal prices** come from Yahoo (New York futures and the US and European aluminum premiums), Westmetall (London) and Sina (Shanghai). The last two are read from their websites and can break if those change. They are in `apps/metals/feeds.py`. South America shows the London price, because no free local price exists.
- **Energy prices** are Yahoo's futures, plus the Government of Alberta's monthly average for Western Canadian Select. **Inflation** comes from the Bank of Canada, the US Bureau of Labor Statistics and the St. Louis Fed.
- **Time zone** is America/Toronto. Set `HUB_TZ` in the service file to change it.
- **Logs:** `journalctl -u regattah-hub -n 50`

## Tests

```
venv/bin/pip install -r requirements-dev.txt
venv/bin/python -m pytest
```
