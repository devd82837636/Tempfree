from .graphql import Dropmail, Maildrop
from .guerrilla import Guerrilla
from .keyed import Mailsac, Testmail
from .mailtm import MailGw, MailTm
from .rest import CatchMail, OneSecMail, TempMailLol, TempMailPlus

# Order = round-robin order. Verified/stable first, experimental/public later.
ALL = [
    MailTm(), Guerrilla(), TempMailPlus(), MailGw(), TempMailLol(),
    Dropmail(), OneSecMail(), CatchMail(), Maildrop(), Mailsac(), Testmail(),
]
BY_NAME = {p.name: p for p in ALL}
