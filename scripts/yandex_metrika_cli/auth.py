"""Customer-owned OAuth onboarding and multiple named profiles."""

import hashlib
import getpass
import os
import re
from datetime import datetime, timezone
from urllib.parse import urlencode

from .errors import AdvisorError, EXIT_AUTH
from .secure_store import secret_store
from .state import StateStore
from .transport import GetOnlyTransport
from .mutation_contracts import live_compatibility_status

TOKEN_ENV = "YANDEX_METRIKA_OAUTH_TOKEN"
BASE_SCOPES = ["metrika:read", "metrika:write"]
PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
CLIENT_RE = re.compile(r"^[A-Za-z0-9._-]{4,200}$")


class AuthService:
    def __init__(self, *, state=None, secrets=None, transport=None, env=None):
        self.state = state or StateStore(env=env)
        self.secrets = secrets or secret_store(env=env)
        self.transport = transport or GetOnlyTransport()
        self.env = os.environ if env is None else env

    @staticmethod
    def consent_preview(organization=False):
        scopes = BASE_SCOPES + (["passport:business"] if organization else [])
        return {
            "applicationOwner": "customer",
            "scopes": scopes,
            "providerPermission": {
                "metrika:read": "Read counters, settings and statistics.",
                "metrika:write": "Technically permits changes and uploads in Yandex Metrica; requested now for version 2.",
                "passport:business": "Required only for an organization login." if organization else "Not requested.",
            },
            "pluginCapability": "Version 2.0.0 keeps analytics GET-only and permits only protected action/URL goal apply after a fresh immutable plan and exact SHA confirmation; all four allowlisted create/update paths have controlled live mutation and independent readback verification.",
            "futureConfirmation": "OAuth consent never authorizes a specific change; every protected goal change requires an immutable plan and exact SHA-256 confirmation.",
        }

    @classmethod
    def guide(cls, client_id=None, organization=False):
        preview = cls.consent_preview(organization)
        authorization_url = None
        if client_id:
            if not CLIENT_RE.fullmatch(client_id): raise AdvisorError("CLIENT_ID_INVALID", "Client ID has an invalid format.")
            authorization_url = "https://oauth.yandex.ru/authorize?" + urlencode({"response_type": "token", "client_id": client_id})
        return {
            "existingAccountRequired": True,
            "applicationUrl": "https://oauth.yandex.ru/client/new",
            "applicationType": "For API access or debugging",
            "onboarding": {
                "preferredMode": "assisted-with-user-permission",
                "offerAssistanceBeforeManualInstructions": True,
                "discoveryOrder": ["yandex-metrika-local-profiles", "compatible-yandex-plugin-metadata", "yandex-oauth-applications-in-authorized-browser"],
                "permissionScope": "Open Yandex OAuth pages, inspect existing applications and prepare the exact setup. Creation or permission changes require an explicit exact preview unless already included in the user's permission.",
                "userOnlyActions": ["sign-in", "ambiguous-account-selection", "captcha", "2FA", "OAuth-consent", "local-secret-entry"],
                "reusePolicy": "Prefer one customer-owned compatible application. If scopes are missing, prefer an explicit scope expansion and a new token over a duplicate application.",
            },
            "consent": preview,
            "authorizationUrl": authorization_url,
            "safeTransfer": "The agent should launch setup --interactive in a user-visible console. Paste the token only into its hidden prompt.",
            "automationFallback": f"Automation may use {TOKEN_ENV} for one local process; never paste the token into chat or a CLI argument.",
            "nextCommand": "auth setup --interactive --profile <name> --client-id <id> --organization --json" if organization else "auth setup --interactive --profile <name> --client-id <id> --json",
        }

    def setup(self, profile_id, client_id, organization=False, interactive=False, secret_reader=None):
        if not PROFILE_RE.fullmatch(profile_id): raise AdvisorError("PROFILE_ID_INVALID", "Profile must use lowercase letters, digits and hyphens.")
        if not CLIENT_RE.fullmatch(client_id): raise AdvisorError("CLIENT_ID_INVALID", "Client ID has an invalid format.")
        reader = secret_reader or getpass.getpass
        token = reader("OAuth token (input hidden): ") if interactive else self.env.get(TOKEN_ENV, "")
        if not token or any(ord(char) < 33 or ord(char) > 126 for char in token):
            code = "TOKEN_INPUT_MISSING" if interactive else "TOKEN_ENV_MISSING"
            message = "Enter the token in the hidden local prompt." if interactive else f"Set {TOKEN_ENV} for this process without printing it."
            raise AdvisorError(code, message, EXIT_AUTH)
        identity = self.transport.request("GET", "https://login.yandex.ru/info?format=json", headers={"Authorization": f"OAuth {token}"})
        login = str(identity.get("login") or "").strip()
        returned_client = str(identity.get("client_id") or "").strip()
        if not login: raise AdvisorError("IDENTITY_UNVERIFIED", "Yandex did not return the token identity.", EXIT_AUTH)
        if returned_client and returned_client != client_id:
            raise AdvisorError("CLIENT_ID_MISMATCH", "The token belongs to a different OAuth application.", EXIT_AUTH,
                               details={"expectedClientId": client_id, "actualClientId": returned_client})
        counters = self.transport.request("GET", "https://api-metrika.yandex.net/management/v1/counters?per_page=1", headers={"Authorization": f"OAuth {token}"})
        scopes = BASE_SCOPES + (["passport:business"] if organization else [])
        secret_ref = f"profile:{profile_id}:oauth"
        self.secrets.put(secret_ref, token.encode("ascii"))
        now = datetime.now(timezone.utc).isoformat()
        profile = {"id": profile_id, "clientId": client_id, "login": login, "organization": organization,
                   "declaredScopes": scopes, "scopeEvidence": "declared-during-consent; Yandex does not expose non-mutating scope introspection",
                   "verifiedCapabilities": ["identity:read", "metrika:read"], "writeReadiness": "declared-not-remotely-verifiable",
                   "secretRef": secret_ref, "createdAt": now, "lastDoctorAt": now, "counterCountLowerBound": len(counters.get("counters", []))}
        def save(state):
            if profile_id in state["profiles"]: raise AdvisorError("PROFILE_EXISTS", "A profile with this name already exists.")
            state["profiles"][profile_id] = profile; state["activeProfileId"] = profile_id
        try: self.state.update(save)
        except Exception: self.secrets.delete(secret_ref); raise
        return self.public(profile)

    @staticmethod
    def public(profile):
        return {key: value for key, value in profile.items() if key != "secretRef"}

    def profiles(self):
        state = self.state.read()
        return {"activeProfileId": state.get("activeProfileId"), "profiles": [self.public(item) for item in state["profiles"].values()]}

    def resolve(self, profile_id=None):
        state = self.state.read(); selected = profile_id or state.get("activeProfileId")
        if not selected or selected not in state["profiles"]: raise AdvisorError("PROFILE_NOT_SELECTED", "Select an authorization profile first.", EXIT_AUTH)
        return state["profiles"][selected], self.secrets.get(state["profiles"][selected]["secretRef"]).decode("ascii")

    def use(self, profile_id):
        def select(state):
            if profile_id not in state["profiles"]: raise AdvisorError("PROFILE_NOT_FOUND", "Authorization profile was not found.")
            state["activeProfileId"] = profile_id
        self.state.update(select); return {"activeProfileId": profile_id}

    def status(self, profile_id=None):
        profile, _ = self.resolve(profile_id); return self.public(profile)

    def doctor(self, profile_id=None):
        profile, token = self.resolve(profile_id)
        identity = self.transport.request("GET", "https://login.yandex.ru/info?format=json", headers={"Authorization": f"OAuth {token}"})
        if str(identity.get("login")) != profile["login"]: raise AdvisorError("PROFILE_IDENTITY_CHANGED", "Token identity no longer matches the profile.", EXIT_AUTH)
        counters = self.transport.request("GET", "https://api-metrika.yandex.net/management/v1/counters?per_page=1000", headers={"Authorization": f"OAuth {token}"})
        return {"profile": self.public(profile), "identityVerified": True, "readCapabilityVerified": True,
                "writeScope": profile.get("writeReadiness", "declared-not-remotely-verifiable"), "analyticsTransportMutationCapability": False,
                "protectedGoalMutations": {"maturity": "stable", "applyAvailable": True, "liveCompatibility": live_compatibility_status()},
                "counters": [{"id": item.get("id"), "name": item.get("name"), "permission": item.get("permission")} for item in counters.get("counters", [])]}

    def mark_write_verified(self, profile_id):
        now = datetime.now(timezone.utc).isoformat()
        def mark(state):
            if profile_id not in state["profiles"]: raise AdvisorError("PROFILE_NOT_FOUND", "Authorization profile was not found.")
            profile = state["profiles"][profile_id]
            profile["writeReadiness"] = "verified-by-successful-goal-mutation-readback"
            profile["writeVerifiedAt"] = now
        self.state.update(mark)
        return {"profileId": profile_id, "writeReadiness": "verified-by-successful-goal-mutation-readback"}

    def revoke(self, profile_id):
        profile, _ = self.resolve(profile_id)
        return {"profile": self.public(profile), "remoteMutationPerformed": False,
                "instruction": "Revoke the application grant in Yandex ID, then run auth forget-local with the exact profile name.",
                "url": "https://id.yandex.ru/security/app-passwords"}

    def forget(self, profile_id, confirmation):
        if confirmation != profile_id: raise AdvisorError("CONFIRMATION_MISMATCH", "Exact profile confirmation is required.")
        removed = {}
        def drop(state):
            if profile_id not in state["profiles"]: raise AdvisorError("PROFILE_NOT_FOUND", "Authorization profile was not found.")
            removed.update(state["profiles"].pop(profile_id))
            if state.get("activeProfileId") == profile_id: state["activeProfileId"] = next(iter(state["profiles"]), None)
        self.state.update(drop); self.secrets.delete(removed["secretRef"])
        return {"profileId": profile_id, "localCredentialDeleted": True, "remoteGrantRevoked": False}
