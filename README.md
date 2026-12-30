# Linkpass

[![Tests](https://github.com/amiraaaaaaaaaaaaa/SaaS-pr/actions/workflows/tests.yml/badge.svg)](https://github.com/amiraaaaaaaaaaaaa/SaaS-pr/actions/workflows/tests.yml)

A link shortener with a paid plan, built with Django, PostgreSQL and Stripe.

You paste a long link, get a short one, and see how many people click it. The free plan has 5 links. Pro has no limit, and adds a chart of clicks per day, the sites people came from, and a QR code for every link.

Shortening a link is the easy part. Most of the work here is about what happens around it: taking payments without charging anyone twice, giving access only after a real payment, taking it away after a cancellation, and staying correct when Stripe or the mail service is down.

**Live:** [saas-pr-production.up.railway.app](https://saas-pr-production.up.railway.app). Payments run in Stripe **test mode**, so no real money moves. The first visit can be slow, because the free server sleeps when nobody uses it.

![The home page](docs/home.png)

![The stats page of one link, with a chart, sources and a QR code](docs/stats.png)

*The Pro stats page, running locally with sample data. The chart is plain HTML and CSS, with no chart library.*

**Built with:** Python 3.12, Django 5.2, PostgreSQL, Stripe, django-allauth (sign-in), Brevo (email), Docker, GitHub Actions, Railway. The pages are Django templates with one CSS file and about 30 lines of JavaScript.

## Features

| | |
|---|---|
| **Short links** | random 6-character codes, without letters that look alike (`0`/`O`, `1`/`l`) |
| **Click stats** | total clicks for everyone; a 30-day chart and top sources on Pro; no IP addresses are saved |
| **QR codes** | an SVG for every Pro link, to show or download |
| **Plans** | $10 a month or $100 a year, paid on Stripe's own page, so card numbers never reach this app |
| **Manage billing** | change the plan, cancel it or see invoices in Stripe's customer portal |
| **Webhooks** | signature check, safe to receive twice or in the wrong order |
| **Accounts** | sign-up, email confirmation, password reset, and sign-in with GitHub |
| **Limits** | too many sign-in or password tries from one address get a `429` |
| **Admin** | plans, prices, customers and links; a scam link can be turned off |
| **Outages** | sign-up still works when Stripe or the mail service is down |
| **Docker and CI** | every push runs the tests on PostgreSQL, checks migrations, then builds and starts the Docker image |

## Quick start

You need **Python 3.12+**. Without a `DATABASE_URL` the app uses a SQLite file, so there is no database to install.

```bash
git clone https://github.com/amiraaaaaaaaaaaaa/SaaS-pr.git
cd SaaS-pr
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example src/.env          # Windows: copy .env.example src\.env

cd src
python manage.py vendor_pull      # downloads the base CSS
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open http://localhost:8000. Short links and the free plan work right away. Emails are printed in the terminal.

### Try a payment

1. Put your Stripe **test** key (`sk_test_...`) in `src/.env` as `STRIPE_SECRET_KEY`.
2. In `/admin/`, create a group and a subscription. Give the subscription that group, the "Pro Perm" permission and a price. Saving creates the product and the price in Stripe.
3. With the [Stripe CLI](https://docs.stripe.com/stripe-cli), run `stripe listen --forward-to localhost:8000/webhooks/stripe/`. Put the `whsec_...` value it prints in `src/.env` as `STRIPE_WEBHOOK_SECRET`, and restart the server.
4. Sign up as a new user and subscribe with the test card `4242 4242 4242 4242`, any future date and any code.

### Settings

They are environment variables, or lines in `src/.env`:

| Variable | Default | What it does |
|---|---|---|
| `DJANGO_SECRET_KEY` | required | signs sessions and password reset links |
| `DJANGO_DEBUG` | `0` | `1` on your computer; `0` turns on HTTPS-only mode |
| `DATABASE_URL` | SQLite file | for example `postgres://user:password@localhost:5432/linkpass` |
| `STRIPE_SECRET_KEY` | empty | the app refuses to start with a **live** key when debug is on |
| `STRIPE_WEBHOOK_SECRET` | empty | without it every webhook is refused |
| `BREVO_API_KEY` | empty | sends email through Brevo |
| `DEFAULT_FROM_EMAIL` | empty | the sender; it must be verified in Brevo |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | empty | sends email through SMTP instead, for example Gmail |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | empty | turns on "Sign in with GitHub" |

### Deploying

Railway builds the `Dockerfile` on every push to `master`. The container runs the migrations first and starts only if they work. In the Stripe dashboard, add a webhook endpoint for `/webhooks/stripe/` with the events `checkout.session.completed` and `customer.subscription.created`, `.updated` and `.deleted`, and turn on the customer portal. For GitHub sign-in, add `https://<your site>/accounts/github/login/callback/` to the redirect addresses of the OAuth app.

Two commands help after that:

```bash
python manage.py set_prices "Pro Plan" --month 10 --year 100   # new prices on, old ones off
python manage.py sync_subs                                     # give each plan's permissions to its groups
```

## How it works

### The big picture

```mermaid
flowchart LR
    V([Visitor]) -->|short link| APP
    U([User]) -->|pages and forms| APP
    subgraph Railway
        APP["Django + gunicorn<br/>1 process, 4 threads"]
        DB[(PostgreSQL)]
        APP <--> DB
    end
    APP -->|customers, checkout, portal| S[Stripe]
    S -->|webhooks| APP
    APP -->|emails over HTTPS| B[Brevo]
    APP <-->|sign-in| G[GitHub]
```

### How a payment gives access

```mermaid
sequenceDiagram
    participant U as User
    participant A as Linkpass
    participant S as Stripe
    U->>A: Subscribe
    A->>S: Does this customer already have a plan?
    S-->>A: No
    A->>S: Close old payment pages, open a new one
    A-->>U: Go to the payment page
    U->>S: Pays with a card
    S-->>U: Back to Linkpass, "Thank you"
    Note over A: This page gives no access.<br/>Anyone can open its address.
    S->>A: Webhook: something changed for this customer
    Note over A: Check the signature,<br/>lock the customer row
    A->>S: What plan does the customer have now?
    S-->>A: Pro, active
    Note over A: Save the plan, add the user to its group
```

Cancelling goes the same way. Stripe keeps the plan until the paid month ends, then calls the webhook, and the access goes away.

The code never asks "did this user pay?". It asks for a permission, `subscriptions.pro`. A plan has groups, groups have permissions, and paying puts the user in the group. The admin can also give someone that permission directly, without a payment.

### How a short link works

```mermaid
flowchart LR
    R([GET /l/mJ3qK9/]) --> F{Is there<br/>such a code?}
    F -->|no, or turned off| N[404]
    F -->|yes| B{Is it a bot?}
    B -->|yes| T
    B -->|no| C[Save one click:<br/>time and source site]
    C --> T[302 to the long link]
```

### The tables

```mermaid
erDiagram
    USER ||--o{ LINK : owns
    LINK ||--o{ CLICK : counts
    USER ||--|| CUSTOMER : "is in Stripe as"
    USER ||--o| USERSUBS : has
    SUBSCRIPTION ||--o{ USERSUBS : "is given by"
    SUBSCRIPTION ||--o{ PRICE : "monthly, yearly"
    SUBSCRIPTION }o--o{ GROUP : opens
    LINK {
        string code UK "indexed"
        string target
        bool blocked
    }
    CLICK {
        datetime created_at "indexed with link"
        string source "site name only"
    }
    CUSTOMER {
        string stripe_id
        bool init_email_confirmed
    }
```

## Design decisions

**The webhook gives access, not the "Thank you" page.** After paying, Stripe sends the user back to a success page. Anyone can type that address without paying, so it only shows a message.

**The webhook does not trust its own details.** Stripe can send an event twice, or an old one after a new one. If the app copied the details from each event, a late "active" could bring back a cancelled plan. Instead, the event only means "something changed". The app then asks Stripe for the current state and copies that. Running it again changes nothing.

**One webhook at a time per customer.** `select_for_update()` locks the customer's row, so two webhooks at the same moment cannot overwrite each other.

**Nobody pays twice.** Before checkout the app asks Stripe, not its own database, if the customer already has a plan, because its own copy can be a few seconds old. It also closes payment pages left open in other tabs.

**The free limit is checked under a lock.** Without it, two requests at the same moment could both see 4 links and both add one.

**302, not 301.** Browsers remember a 301 and skip this server the next time, so later clicks would not be counted.

**Random codes from `secrets`.** With codes like 1, 2, 3 anyone could open other people's links one by one.

**Someone else's link gives a 404, not a 403.** A 403 would confirm that the link exists.

**No IP addresses.** The stats need the time and the source site, so nothing else is saved.

**A price cannot be edited.** Stripe does not allow changing the amount of a price, so the site would show one number and charge another. The admin refuses the change. `set_prices` adds a new price and turns the old one off.

**GitHub opens an existing account only with a confirmed email.** If GitHub says the address is confirmed, the user gets into the account they already have. If not, they don't, because anyone can type a stranger's address into a GitHub profile. If the *local* account never confirmed the address, its old password stops working, in case someone else had signed up with it first.

**Threads, not more processes.** A checkout waits for Stripe. With one plain worker, everybody else waited too. Now four threads share one process. The sign-in limits live in that process's memory, so with several processes each would count on its own.

## Tests

```bash
cd src
python manage.py test
```

84 tests cover:

- **Payments:** access after paying, no access after cancelling, late and repeated events, a wrong signature, a second purchase, Stripe being down.
- **Plans:** permissions and groups, switching plans, groups given by hand, new prices.
- **Links:** the free limit, redirects, bots, broken referrers, dangerous addresses such as `javascript:`, other people's links, pages of links.
- **Stats:** the chart's empty days, old clicks, what the free plan must not see.
- **Accounts:** sign-up, email confirmation, a mail service that is down, a used password link, limits per visitor.
- **GitHub sign-in:** the whole flow, including an address GitHub did not confirm.

The tests never call the real Stripe, GitHub or Brevo. GitHub Actions runs them on PostgreSQL, the same kind of database as the live site, because SQLite ignores row locks.

## Numbers

Measured on a 4-core cloud VM (Intel Xeon 2.3 GHz, Linux) with PostgreSQL 16 and the same gunicorn settings as in the `Dockerfile`. The load tool, [autocannon](https://github.com/mcollina/autocannon), ran on the same machine for 8 seconds per test. These are not numbers from the live site, which runs on a much smaller free server.

| Request | Connections | Requests/s | p50 | p99 |
|---|---|---|---|---|
| Short link (finds it, saves the click, redirects) | 1 | 412 | 2 ms | 4 ms |
| Short link | 50 | 433 | 113 ms | 137 ms |
| Pricing page | 1 | 222 | 4 ms | 7 ms |
| Pricing page | 50 | 133 | 371 ms | 442 ms |

There were no errors. More connections do not give more requests per second, because Python runs one thread at a time. Threads help with something else: one slow request no longer blocks the rest.

| Opening a short link while another request takes 1 second | Time |
|---|---|
| Before: one plain worker | 900 ms |
| Now: 4 threads | 5 ms |

With **one million clicks** on a single link, the database work takes:

| Query | Time |
|---|---|
| Find a link by its code | 0.7 ms |
| Total clicks | 32 ms |
| Top sources | 63 ms |
| 30-day chart | 113 ms |

Redirects stay fast because of the index on `code`. The stats get slower as clicks grow.

## Problems found along the way

**Paying gave nothing.** On the live site the Pro plan had a group, but the group had no permissions. A payment would have worked, and the user would still have been on the free plan. `sync_subs` fixed it, and now saving a plan in the admin does the same.

**One person could lock out everyone.** Sign-in and password pages allow a few tries per IP address. On Railway, Django sees the address of Railway's proxy, which is the same for all visitors, so they all shared one limit. It showed up when two people were testing the password page and got "Too many requests". The app now reads the visitor's address from `X-Real-IP`, which Railway always overwrites, so it cannot be faked.

**The password changed, but the page said it had not.** A reset link works once. After a double click on the button, the first press changed the password and the second one showed an error with a form that could not work. Now a form is sent only once, and a used link explains what happened.

**GitHub sign-in trusted too much.** An old setting treated every address from GitHub as confirmed. It did no harm until accounts were matched by email. With both, a stranger could have added your address on GitHub and opened your account. The setting is gone, and a test keeps it that way.

**The site said "email sent" when it could not send email.** Railway blocks SMTP on the free plan, so confirmation emails never left, and people waited for them. Email now goes through Brevo's HTTPS API. Without any mail service, the site says so and does not ask for a confirmation.

**Links in a random order.** Counting clicks in the same query made Django drop the default order of the links. It usually looked right, so nobody noticed until pages were added and Django printed a warning. Now the order is written in the query, and a test checks it.

## Trade-offs

- **Stripe's pages instead of a card form on the site.** They look less like the rest of the site, but card numbers never touch this server.
- **Django's permissions instead of an `is_pro` field.** It takes more tables to explain, but a new plan needs no new code.
- **Webhooks handled inside the request, without a queue.** It is simpler, and if something fails, Stripe sends the event again. With many customers, a queue would be better.
- **Every click is a row.** Any question about the past can be answered later, but the stats get slower with millions of clicks.
- **Server-rendered pages instead of React.** There is little to update without a reload, and there is no build step.

## Project layout

```
src/links/           short links, clicks, stats, QR codes
src/subscriptions/   plans, prices, checkout, webhook, set_prices and sync_subs
src/customers/       the link between a user and a Stripe customer, sign-up emails
src/helpers/         every call to Stripe, in one file
src/profiles/        user pages, for the admin
src/visits/          counts visits to the home page
src/commando/        vendor_pull, which downloads the base CSS
src/amircfe/         settings and main URLs
src/templates/       pages
src/staticfiles/     CSS, JavaScript, font and icon
docs/                screenshots for this README
Dockerfile           the image Railway runs
.github/workflows/   CI
```

## What to add next

- **Daily totals in their own table**, so the stats stay fast with millions of clicks.
- **A check for scam links** with a service such as Google Safe Browsing. Now the admin turns them off by hand.
- **Your own words in a link**, such as `/l/my-cv/`.
- **A better bot filter.** The list catches only bots that say who they are.
- **More currencies.** Prices are in US dollars, and Stripe converts them.
