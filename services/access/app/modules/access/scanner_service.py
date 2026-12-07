"""Trusted biometric-scanner check-in orchestration."""

from dataclasses import dataclass
from http import HTTPStatus

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.models.access import AccessZone, DeniedAccessAttempt, DeniedAccessReason
from app.modules.access.access_service import AccessService, CheckInResult
from app.modules.access.readers import IdentityReader
from app.modules.access.schemas import DeviceCheckInRequest
from shared.base_service import BaseService
from shared.helpers import utc_now


@dataclass(frozen=True, slots=True)
class AuthenticatedScanner:
    zone: AccessZone
    key_fingerprint: str


class ScannerCheckInService(BaseService):
    """Applies trusted scanner matches without loading every member profile."""

    def __init__(self, access: AccessService, identity: IdentityReader) -> None:
        self.access = access
        self.identity = identity

    async def check_in(
        self,
        session: AsyncSession,
        payload: DeviceCheckInRequest,
        scanner: AuthenticatedScanner,
        *,
        commit: bool = True,
    ) -> CheckInResult:
        """Check a scanned member in. A refused scan is saved as a DeniedAccessAttempt before
        the error is raised, so every refusal is audited."""
        if payload.confidence < get_settings().biometric_min_confidence:
            await self._record_denial(session, payload, scanner, DeniedAccessReason.LOW_CONFIDENCE)
            await self.save(session, commit=commit)
            raise AppError("biometric confidence is too low", HTTPStatus.FORBIDDEN)

        # Identity owns biometric templates; its snapshot maps a template to its member.
        member_id = await self.identity.user_for_template(payload.template_id)
        if member_id is None:
            await self._record_denial(
                session, payload, scanner, DeniedAccessReason.UNKNOWN_TEMPLATE
            )
            await self.save(session, commit=commit)
            raise AppError("unknown biometric template", HTTPStatus.FORBIDDEN)

        try:
            return await self.access.check_in(
                session, member_id, scanner.zone, source="face_recognition", commit=commit
            )
        except AppError as error:
            reason = (
                DeniedAccessReason.ZONE_FULL
                if error.status_code == HTTPStatus.CONFLICT
                else DeniedAccessReason.ACCESS_DENIED
            )
            await self._record_denial(session, payload, scanner, reason)
            await self.save(session, commit=commit)
            raise

    async def _record_denial(
        self,
        session: AsyncSession,
        payload: DeviceCheckInRequest,
        scanner: AuthenticatedScanner,
        reason: DeniedAccessReason,
    ) -> None:
        session.add(
            DeniedAccessAttempt(
                biometric_template_id=payload.template_id,
                scanner_key_fingerprint=scanner.key_fingerprint,
                zone=scanner.zone,
                confidence=payload.confidence,
                reason=reason,
                occurred_at=utc_now(),
            )
        )
