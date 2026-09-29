import json
import time
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

import jwt
import requests
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from tasks.models import Task

from .models import FranceConnectIdentity

FC = "https://fc.test/api/v2"
SECRET = "client-secret-suffisamment-long-pour-hs256"
FC_SETTINGS = dict(
    FC_BASE_URL=FC,
    OIDC_RP_CLIENT_ID="client-id",
    OIDC_RP_CLIENT_SECRET=SECRET,
    OIDC_OP_AUTHORIZATION_ENDPOINT=f"{FC}/authorize",
    OIDC_OP_TOKEN_ENDPOINT=f"{FC}/token",
    OIDC_OP_USER_ENDPOINT=f"{FC}/userinfo",
    OIDC_OP_JWKS_ENDPOINT=f"{FC}/jwks",
)
USERINFO = {"sub": "sub-melaine", "given_name": "Mélaine", "family_name": "Trois", "email": "melaine@example.fr"}

EC_KEY = ec.generate_private_key(ec.SECP256R1())
JWKS = {"keys": [{**json.loads(jwt.algorithms.ECAlgorithm.to_jwk(EC_KEY.public_key())), "kid": "k1", "alg": "ES256"}]}


def sign(payload, alg="HS256"):
    if alg == "ES256":
        return jwt.encode(payload, EC_KEY, algorithm="ES256", headers={"kid": "k1"})
    return jwt.encode(payload, SECRET, algorithm=alg)


def id_token(nonce, alg="HS256", **claims):
    now = int(time.time())
    return sign({"iss": FC, "aud": "client-id", "sub": "sub-melaine", "nonce": nonce,
                 "iat": now, "exp": now + 60, **claims}, alg)


def http_response(body, content_type="application/json", status=200):
    response = MagicMock(status_code=status, headers={"content-type": content_type})
    response.text = body if isinstance(body, str) else json.dumps(body)
    response.json.return_value = body
    response.raise_for_status.side_effect = (
        requests.HTTPError(f"{status}") if status >= 400 else None
    )
    return response


@override_settings(**FC_SETTINGS)
class FranceConnectFlowTest(TestCase):
    """Cinématique complète avec mozilla-django-oidc, seuls les appels HTTP vers FC sont simulés"""

    def start_login(self, next_url=None):
        url = reverse("oidc_authentication_init") + (f"?next={next_url}" if next_url else "")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        params = parse_qs(urlparse(response.url).query)
        return params["state"][0], params["nonce"][0]

    def callback(self, state, nonce, alg="HS256", userinfo=USERINFO, userinfo_as_jwt=True,
                 token_claims=None, follow=False):
        token = id_token(nonce, alg, sub=userinfo["sub"], **(token_claims or {}))
        if userinfo_as_jwt:
            userinfo_response = http_response(sign({"iss": FC, "aud": "client-id", **userinfo}, alg), "application/jwt")
        else:
            userinfo_response = http_response(userinfo)

        def fake_get(url, **kwargs):
            return http_response(JWKS) if url.endswith("/jwks") else userinfo_response

        with patch("mozilla_django_oidc.auth.requests.post",
                   return_value=http_response({"access_token": "at", "id_token": token})) as post, \
                patch("mozilla_django_oidc.auth.requests.get", side_effect=fake_get):
            response = self.client.get(reverse("fc_callback"), {"code": "le-code", "state": state}, follow=follow)
        return response, post

    # --- Démarrage ---

    def test_login_page_has_franceconnect_button(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, "Se connecter avec")
        self.assertContains(response, reverse("oidc_authentication_init"))

    def test_authenticate_redirects_to_franceconnect(self):
        response = self.client.get(reverse("oidc_authentication_init"))
        url = urlparse(response.url)
        params = parse_qs(url.query)

        self.assertEqual(f"{url.scheme}://{url.netloc}{url.path}", f"{FC}/authorize")
        self.assertEqual(params["client_id"], ["client-id"])
        self.assertEqual(params["redirect_uri"], ["http://testserver/callback"])
        self.assertEqual(params["acr_values"], ["eidas1"])
        self.assertIn("given_name", params["scope"][0])
        self.assertIn("nonce", params)

    # --- Création / réutilisation du compte ---

    def test_first_login_creates_account(self):
        state, nonce = self.start_login()
        response, post = self.callback(state, nonce, follow=True)

        self.assertRedirects(response, reverse("list"))
        self.assertContains(response, "Compte créé via FranceConnect")
        self.assertEqual(post.call_args.kwargs["data"]["redirect_uri"], "http://testserver/callback")

        user = get_user_model().objects.get(franceconnect__sub="sub-melaine")
        self.assertEqual(user.username, "melaine.trois")
        self.assertEqual(user.first_name, "Mélaine")
        self.assertEqual(user.email, "melaine@example.fr")
        self.assertFalse(user.has_usable_password())
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.id)
        self.assertIn("oidc_id_token", self.client.session)

    def test_second_login_reuses_account(self):
        state, nonce = self.start_login()
        self.callback(state, nonce)
        self.client.logout()
        state, nonce = self.start_login()
        self.callback(state, nonce)

        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(FranceConnectIdentity.objects.count(), 1)

    def test_account_is_found_by_sub_not_by_email(self):
        get_user_model().objects.create_user("alice", email="melaine@example.fr", password="x")
        state, nonce = self.start_login()
        self.callback(state, nonce)

        user = get_user_model().objects.get(franceconnect__sub="sub-melaine")
        self.assertNotEqual(user.username, "alice")

    def test_username_conflict_with_local_account(self):
        get_user_model().objects.create_user("melaine.trois", password="x")
        state, nonce = self.start_login()
        self.callback(state, nonce)

        self.assertTrue(get_user_model().objects.filter(username="melaine.trois2").exists())

    def test_es256_tokens_verified_with_jwks(self):
        state, nonce = self.start_login()
        response, _ = self.callback(state, nonce, alg="ES256")

        self.assertRedirects(response, reverse("list"), fetch_redirect_response=False)
        self.assertTrue(FranceConnectIdentity.objects.filter(sub="sub-melaine").exists())

    def test_userinfo_as_plain_json(self):
        state, nonce = self.start_login()
        self.callback(state, nonce, userinfo_as_jwt=False)
        self.assertEqual(FranceConnectIdentity.objects.count(), 1)

    def test_fc_user_only_sees_own_watchlist(self):
        other = get_user_model().objects.create_user("bob", password="x")
        Task.objects.create(user=other, title="Série de Bob")
        state, nonce = self.start_login()
        self.callback(state, nonce)

        self.assertNotContains(self.client.get(reverse("list")), "Série de Bob")

    def test_redirects_to_next_after_login(self):
        state, nonce = self.start_login(next_url="/explore/top-netflix/")
        response, _ = self.callback(state, nonce)
        self.assertEqual(response.url, "/explore/top-netflix/")

    # --- Refus ---

    def assert_refused(self, response):
        self.assertRedirects(response, reverse("login"))
        self.assertContains(response, "Connexion FranceConnect impossible")
        self.assertEqual(get_user_model().objects.count(), 0)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_rejects_unknown_state(self):
        _, nonce = self.start_login()
        response, post = self.callback("state-forge", nonce, follow=True)
        self.assert_refused(response)
        post.assert_not_called()

    def test_rejects_wrong_nonce(self):
        state, _ = self.start_login()
        response, _ = self.callback(state, "autre-nonce", follow=True)
        self.assert_refused(response)

    def test_rejects_token_for_another_client(self):
        state, nonce = self.start_login()
        response, _ = self.callback(state, nonce, token_claims={"aud": "un-autre-fs"}, follow=True)
        self.assert_refused(response)

    def test_rejects_token_from_another_issuer(self):
        state, nonce = self.start_login()
        response, _ = self.callback(state, nonce, token_claims={"iss": "https://pirate.example"}, follow=True)
        self.assert_refused(response)

    def test_rejects_userinfo_sub_mismatch(self):
        state, nonce = self.start_login()
        token = id_token(nonce)
        userinfo = http_response(sign({"iss": FC, "aud": "client-id", **USERINFO, "sub": "autre"}), "application/jwt")
        with patch("mozilla_django_oidc.auth.requests.post",
                   return_value=http_response({"access_token": "at", "id_token": token})), \
                patch("mozilla_django_oidc.auth.requests.get", return_value=userinfo):
            response = self.client.get(reverse("fc_callback"), {"code": "c", "state": state}, follow=True)
        self.assert_refused(response)

    def test_franceconnect_token_error(self):
        state, _ = self.start_login()
        with patch("mozilla_django_oidc.auth.requests.post",
                   return_value=http_response({"error": "invalid_grant"}, status=400)):
            response = self.client.get(reverse("fc_callback"), {"code": "c", "state": state}, follow=True)
        self.assert_refused(response)

    def test_error_returned_by_franceconnect(self):
        state, _ = self.start_login()
        response = self.client.get(reverse("fc_callback"), {
            "error": "access_denied", "error_description": "Usager a annulé", "state": state,
        }, follow=True)
        self.assertContains(response, "Usager a annulé")

    # --- Déconnexion ---

    def test_logout_redirects_to_franceconnect(self):
        state, nonce = self.start_login()
        self.callback(state, nonce)
        token = self.client.session["oidc_id_token"]

        self.assertContains(self.client.get(reverse("list")), reverse("oidc_logout"))
        response = self.client.post(reverse("oidc_logout"))

        self.assertTrue(response.url.startswith(f"{FC}/session/end?"))
        params = parse_qs(urlparse(response.url).query)
        self.assertEqual(params["id_token_hint"], [token])
        self.assertEqual(params["post_logout_redirect_uri"], ["http://testserver/logout-callback"])
        self.assertIn("state", params)
        self.assertNotIn("_auth_user_id", self.client.session)

        callback = self.client.get(reverse("fc_logout_callback"), follow=True)
        self.assertContains(callback, "déconnecté de FranceConnect")

    def test_local_user_keeps_django_logout(self):
        self.client.force_login(get_user_model().objects.create_user("alice", password="x"))
        self.assertContains(self.client.get(reverse("list")), f'action="{reverse("logout")}"')

    def test_local_login_still_works(self):
        get_user_model().objects.create_user("alice", password="motdepasse-solide-42")
        response = self.client.post(reverse("login"), {"username": "alice", "password": "motdepasse-solide-42"})
        self.assertRedirects(response, reverse("list"))
