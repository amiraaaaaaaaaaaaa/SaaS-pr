# Linkpass

Paste a long link, get a short one, and see how many people click it. The free
plan has 5 links. Pro, paid through Stripe, has unlimited links, a chart of clicks
per day, the sites people came from, and QR codes.

**Live:** https://saas-pr-production.up.railway.app (payments are in Stripe test
mode, and the first visit can be slow because the server sleeps)

**Stack:** Python, Django 5.2, PostgreSQL, Stripe, django-allauth, Docker, Railway

## How a payment gives access

1. The user signs up. Confirming the email creates a customer in Stripe. If the
   site cannot send email, signing up is enough.
2. On `/pricing/` they press Subscribe and pay on a page hosted by Stripe, so
   card numbers never reach this app.
3. Stripe calls `/webhooks/stripe/`. The app checks the signature, then asks
   Stripe which plan the customer has now.
4. The app saves the plan and puts the user in the plan's groups. Groups hold
   permissions, and the code checks them: `subscriptions.pro` removes the link
   limit and opens the chart and the QR codes.

Cancelling works the same way: Stripe calls the webhook and the access goes away.

## How a short link works

1. `/l/<code>/` finds the link by its code. The code has a unique index, so this
   stays fast with many links.
2. The app saves one row in `Click` with the time and the site the person came
   from. It does not save IP addresses.
3. It answers with a 302 redirect to the long link.

## Design decisions

- **302, not 301.** Browsers remember a 301 and skip this server the next time,
  so later clicks would not be counted.
- **The free limit is checked under a lock.** Without it, two requests at the same
  moment could both see 4 links and both add one.
- **Random codes from `secrets`.** With 1, 2, 3 anyone could open other people's
  links one by one.
- **Someone else's link gives 404, not 403.** A 403 would confirm that it exists.
- **Bots are redirected but not counted.** Chat apps open every link to make a
  preview.
- **The webhook gives access, not the success page.** Anyone can open the
  success page URL without paying.
- **The webhook asks Stripe for the current state.** Stripe can send an event
  twice or in the wrong order. The app does not use the details inside the event,
  so an old event cannot bring back a cancelled plan.
- **One webhook at a time per customer.** `select_for_update()` locks the
  customer row, so two webhooks cannot overwrite each other.
- **Nobody pays twice.** Before checkout the app asks Stripe if the user already
  has a subscription, and closes payment pages left open in other tabs.
- **A price cannot be edited.** Stripe does not allow it, so the site would show
  one amount and charge another. Turn the old price off and add a new one.
- **Limits are per visitor.** Sign-in and password pages allow only a few tries
  per IP address. Behind Railway's proxy every visitor looks like one address, so
  the app reads the real one from `X-Real-IP`. Otherwise one person could block
  everyone.
- **Stripe being down does not break signup.** The customer is saved without a
  Stripe id, and checkout tries again later.

## Run it

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example src/.env          # then fill in your Stripe test key

cd src
python manage.py vendor_pull      # downloads the CSS
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

To try a payment:

1. In `/admin/`, create a group and a subscription. Give the subscription that
   group, the "Pro Perm" permission and a price. Saving creates them in Stripe
   and gives the permission to the group.
2. With the [Stripe CLI](https://docs.stripe.com/stripe-cli), run
   `stripe listen --forward-to localhost:8000/webhooks/stripe/`, put the
   `whsec_...` value in `src/.env`, and restart the server.
3. Sign up as a new user and subscribe with the test card `4242 4242 4242 4242`.

Stripe prices cannot be edited. To change them, run
`python manage.py set_prices "Pro Plan" --month 10 --year 100`. It creates the new
prices, then turns the old ones off.

In production, add a webhook endpoint for `/webhooks/stripe/` in the Stripe
dashboard with the events `checkout.session.completed` and
`customer.subscription.created`, `.updated` and `.deleted`, and set
`STRIPE_WEBHOOK_SECRET`. Also turn on the customer portal in the Stripe
dashboard, which the Manage billing button opens. `.env.example` lists every
setting.

## Tests

```bash
cd src
python manage.py test
```

The tests never call the real Stripe. GitHub Actions runs them on PostgreSQL for
every push, fails if a migration is missing, and builds and starts the Docker
image.

## Known limits

- Without an email service, nobody proves that they own their address. Set
  `BREVO_API_KEY` before you take real money.
- Prices are in US dollars only.
- Every click is one row, and totals are counted when a page opens. With millions
  of clicks, daily totals should be saved in their own table.
- The bot list catches honest bots only.
- Links are not checked for scams. The admin can block one.
- Webhooks are handled inside the request. With many users, a queue would be better.
