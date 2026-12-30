import logging

from allauth.account.adapter import DefaultAccountAdapter
from anymail.exceptions import AnymailError

logger = logging.getLogger(__name__)


class AccountAdapter(DefaultAccountAdapter):
    def send_mail(self, template_prefix, email, context):
        # By now the account is already saved. If the mail server is down, keep
        # the signup working: the user can ask for the email again later.
        try:
            super().send_mail(template_prefix, email, context)
        except (OSError, AnymailError):  # network, SMTP and Brevo errors
            logger.exception("Could not send the email %s", template_prefix)
