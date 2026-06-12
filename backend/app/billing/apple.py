"""Apple StoreKit 2 JWS verification (signed transactions + notifications V2).

A JWS from Apple carries its x5c certificate chain in the header. Verification:
each cert is checked as signed by the next, and the chain root must match the
Apple Root CA G3 — fetched once over TLS from apple.com and cached for the
process (the root rotates on a years scale; a restart re-pins). The payload is
then verified against the leaf key (ES256).
"""

from __future__ import annotations

import base64

import httpx
import jwt
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from app.core.errors import UnauthorizedError

_ROOT_CA_URL = "https://www.apple.com/certificateauthority/AppleRootCA-G3.cer"


def _verify_signed_by(cert: x509.Certificate, issuer: x509.Certificate) -> None:
    pub = issuer.public_key()
    if isinstance(pub, ec.EllipticCurvePublicKey):
        pub.verify(
            cert.signature,
            cert.tbs_certificate_bytes,
            ec.ECDSA(cert.signature_hash_algorithm),
        )
    elif isinstance(pub, rsa.RSAPublicKey):
        pub.verify(
            cert.signature,
            cert.tbs_certificate_bytes,
            padding.PKCS1v15(),
            cert.signature_hash_algorithm,
        )
    else:  # pragma: no cover - Apple chains are EC/RSA only
        raise UnauthorizedError("Unsupported certificate in Apple chain.")


class AppleJwsVerifier:
    def __init__(self) -> None:
        self._root: x509.Certificate | None = None

    async def _apple_root(self) -> x509.Certificate:
        if self._root is None:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(_ROOT_CA_URL)
                resp.raise_for_status()
            self._root = x509.load_der_x509_certificate(resp.content)
        return self._root

    async def verify(self, jws: str) -> dict:
        """Validate the x5c chain to Apple's root, then return the payload."""
        try:
            header = jwt.get_unverified_header(jws)
            chain = [
                x509.load_der_x509_certificate(base64.b64decode(c))
                for c in header["x5c"]
            ]
            if len(chain) < 2:
                raise UnauthorizedError("Apple JWS chain too short.")
            for cert, issuer in zip(chain, chain[1:], strict=False):
                _verify_signed_by(cert, issuer)
            root = await self._apple_root()
            anchor = chain[-1]
            if anchor.fingerprint(anchor.signature_hash_algorithm) != root.fingerprint(
                root.signature_hash_algorithm
            ):
                # Chain may omit the root and end at the intermediate — then
                # the intermediate must be signed by the pinned root.
                _verify_signed_by(anchor, root)
            return jwt.decode(
                jws,
                chain[0].public_key(),
                algorithms=["ES256"],
                options={"verify_aud": False},
            )
        except UnauthorizedError:
            raise
        except Exception as exc:
            raise UnauthorizedError("Apple signature could not be verified.") from exc
