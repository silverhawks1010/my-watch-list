import json
import time
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from franceconnect.models import FranceConnectIdentity
from tasks.models import Task

from .models import GoogleIdentity

GOOGLE = {**settings.GOOGLE_OIDC, "OIDC_RP_CLIENT_ID": "google-client-id", "OIDC_RP_CLIENT_SECRET": "google-secret"}
RSA_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
JWKS = {"keys": [{**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(RSA_KEY.public_key())), "kid": "g1", "alg": "RS256"}]}
USERINFO = {"sub": "1234567890", "given_name": "Ada", "family_name": "Lovelace",
            "email": "ada@gmail.com", "email_verified": True}


def id_token(nonce, **claims):
    now = int(time.time())
    payload = {"iss": "https://accounts.google.com", "aud": "google-client-id", "sub": "1234567890",
               "nonce": nonce, "iat": now, "exp": now + 60, **claims}
    return jwt.encode(payload, RSA_KEY, algorithm="RS256", headers={"kid": "g1"})


def http_response(body, status=200):
    response = MagicMock(status_code=status, headers={"content-type": "application/json"})
    response.text = json.dumps(body)
    response.json.return_value = body
    response.raise_for_status.return_value = None
    return response


@override_settings(GOOGLE_OIDC=GOOGLE)
class GoogleFlowTest(TestCase):
    """Connexion Google avec mozilla-django-oidc, seuls les appels HTTP vers Google sont simulés"""

    def start_login(self):
        response = self.client.get(reverse("google_login"))
        self.assertEqual(response.status_code, 302)
        params = parse_qs(urlparse(response.url).query)
        return params["state"][0], params["nonce"][0]

    def callback(self, state, nonce, userinfo=USERINFO, token_claims=None, follow=False):
        token = id_token(nonce, sub=userinfo["sub"], **(token_claims or {}))

        def fake_get(url, **kwargs):
            return http_response(JWKS) if url.endswith("/certs") else http_response(userinfo)

        with patch("mozilla_django_oidc.auth.requests.post",
                   return_value=http_response({"access_token": "at", "id_token": token})) as post, \
                patch("mozilla_django_oidc.auth.requests.get", side_effect=fake_get):
            response = self.client.get(reverse("google_callback"), {"code": "le-code", "state": state}, follow=follow)
        return response, post

    def test_login_page_shows_google_button(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, "Se connecter avec Google")
        self.assertContains(response, reverse("google_login"))

    @override_settings(GOOGLE_OIDC={**GOOGLE, "OIDC_RP_CLIENT_ID": ""})
    def test_button_hidden_and_login_refused_when_not_configured(self):
        self.assertNotContains(self.client.get(reverse("login")), "Se connecter avec Google")
        response = self.client.get(reverse("google_login"), follow=True)
        self.assertContains(response, "La connexion Google n&#x27;est pas configurée")

    def test_redirects_to_google_with_pkce(self):
        response = self.client.get(reverse("google_login"))
        url = urlparse(response.url)
        params = parse_qs(url.query)

        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", "https://accounts.google.com/o/oauth2/v2/auth")
        self.assertEqual(params["client_id"], ["google-client-id"])
        self.assertEqual(params["redirect_uri"], ["http://testserver/google/callback/"])
        self.assertEqual(params["scope"], ["openid email profile"])
        self.assertEqual(params["code_challenge_method"], ["S256"])
        self.assertNotIn("acr_values", params)  # paramètre propre à FranceConnect

    def test_first_login_creates_account(self):
        state, nonce = self.start_login()
        response, post = self.callback(state, nonce, follow=True)

        self.assertRedirects(response, reverse("list"))
        self.assertContains(response, "Compte créé via Google")
        sent = post.call_args.kwargs["data"]
        self.assertEqual(post.call_args.args[0], "https://oauth2.googleapis.com/token")
        self.assertEqual(sent["client_id"], "google-client-id")
        self.assertIn("code_verifier", sent)

        user = get_user_model().objects.get(google__sub="1234567890")
        self.assertEqual(user.username, "ada.lovelace")
        self.assertEqual(user.email, "ada@gmail.com")
        self.assertFalse(user.has_usable_password())
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.id)
        # Pas d'id_token Google en session : la déconnexion reste la déconnexion Django.
        self.assertNotIn("oidc_id_token", self.client.session)
        self.assertContains(self.client.get(reverse("list")), f'action="{reverse("logout")}"')

    def test_second_login_reuses_account(self):
        for _ in range(2):
            state, nonce = self.start_login()
            self.callback(state, nonce)
            self.client.logout()

        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(GoogleIdentity.objects.count(), 1)

    def test_local_account_with_same_email_is_not_hijacked(self):
        local = get_user_model().objects.create_user("ada", email="ada@gmail.com", password="x")
        Task.objects.create(user=local, title="Série privée")
        state, nonce = self.start_login()
        self.callback(state, nonce)

        google_user = get_user_model().objects.get(google__sub="1234567890")
        self.assertNotEqual(google_user.id, local.id)
        self.assertNotContains(self.client.get(reverse("list")), "Série privée")

    def test_google_and_franceconnect_accounts_are_separate(self):
        state, nonce = self.start_login()
        self.callback(state, nonce)

        self.assertEqual(GoogleIdentity.objects.count(), 1)
        self.assertEqual(FranceConnectIdentity.objects.count(), 0)

    def assert_refused(self, response):
        self.assertRedirects(response, reverse("login"))
        self.assertContains(response, "Connexion Google impossible")
        self.assertEqual(get_user_model().objects.count(), 0)

    def test_rejects_token_for_another_client(self):
        state, nonce = self.start_login()
        response, _ = self.callback(state, nonce, token_claims={"aud": "autre-app"}, follow=True)
        self.assert_refused(response)

    def test_rejects_token_from_another_issuer(self):
        state, nonce = self.start_login()
        response, _ = self.callback(state, nonce, token_claims={"iss": "https://pirate.example"}, follow=True)
        self.assert_refused(response)

    def test_rejects_wrong_nonce(self):
        state, _ = self.start_login()
        response, _ = self.callback(state, "autre-nonce", follow=True)
        self.assert_refused(response)

    def test_rejects_unknown_state(self):
        _, nonce = self.start_login()
        response, post = self.callback("state-forge", nonce, follow=True)
        self.assert_refused(response)
        post.assert_not_called()

    def test_user_cancels_on_google(self):
        state, _ = self.start_login()
        response = self.client.get(reverse("google_callback"), {"error": "access_denied", "state": state}, follow=True)
        self.assertContains(response, "Connexion Google impossible : access_denied")

    def test_google_code_is_not_sent_to_franceconnect(self):
        state, nonce = self.start_login()
        _, post = self.callback(state, nonce)

        urls = [call.args[0] for call in post.call_args_list]
        self.assertEqual(urls, ["https://oauth2.googleapis.com/token"])
