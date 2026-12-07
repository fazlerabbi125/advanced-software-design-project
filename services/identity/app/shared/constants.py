"""Constants used only by the identity service."""

# Every event identity publishes goes to this Redis stream.
IDENTITY_EVENT_STREAM = "events:identity"
MIN_PASSWORD_LENGTH = 12
MAX_BIOMETRIC_IMAGE_BYTES = 5 * 1024 * 1024
MAX_BIOMETRIC_IMAGE_PIXELS = 16_000_000
ALLOWED_BIOMETRIC_IMAGE_TYPES = frozenset({"image/jpeg", "image/jpg", "image/png"})
BIOMETRIC_IMAGE_SUFFIXES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
}
BIOMETRIC_UPLOAD_CHUNK_BYTES = 1024 * 1024
FACE_DETECTION_SCALE_FACTOR = 1.1
FACE_DETECTION_MIN_NEIGHBORS = 5
FACE_DETECTION_MIN_SIZE = (80, 80)
