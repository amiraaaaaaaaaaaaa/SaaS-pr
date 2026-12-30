# SaaS

A Django app where users sign up, pay for a plan with Stripe, and get access to
the pages that their plan includes.

**Stack:** Python, Django 5.2, PostgreSQL, Stripe, django-allauth, Docker, Railway

## How a payment gives access

1. The user signs up. Confirming the email creates a customer in Stripe. If the
   site cannot send email, signing up is enough.
2. On `/pricing/` they press Subscribe and pay on a page hosted by Stripe, so
   card numbers never reach this app.
3. Stripe calls `/webhooks/stripe/`. The app checks the signature, then asks
   Stripe which plan the customer has now.
4. The app saves the plan and puts the user in the plan's groups. Groups hold
   permissions, and pages check them, for example `subscriptions.pro` on
   `/protected/pro/`.

Cancelling works the same way: Stripe calls the webhook and the access goes away.

## Design decisions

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
- **Stripe being down does not break signup.** The customer is saved without a
  Stripe id, and checkout tries again later.

## Run it

```bash
python -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example src/.env          # then fill in your Stripe test key

cd src
python manage.py vendor_pull      # downloads the CSS and JS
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
- Webhooks are handled inside the request. With many users, a queue would be better.
