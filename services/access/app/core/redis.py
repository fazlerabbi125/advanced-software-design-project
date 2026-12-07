from app.core.config import get_settings
from shared.redis import RedisClientProvider

redis_provider = RedisClientProvider(get_settings().cache_redis_url)
get_redis_client = redis_provider.get
close_redis_client = redis_provider.close
is_cache_redis_available = redis_provider.is_available
