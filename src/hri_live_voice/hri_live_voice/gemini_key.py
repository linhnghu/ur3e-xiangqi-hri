"""Save the Gemini key in the user's persistent Linux login collection, with env fallback."""
from contextlib import suppress
import getpass
import os

GEMINI_HOST = 'https://generativelanguage.googleapis.com'
GEMINI_CHAT_BASE = GEMINI_HOST + '/v1beta/openai'


def _store(schema_name='local.hri_xiangqi.Gemini'):
    import gi
    gi.require_version('Secret', '1')
    from gi.repository import Secret
    schema = Secret.Schema.new(schema_name, Secret.SchemaFlags.NONE,
                               {'endpoint': Secret.SchemaAttributeType.STRING})
    return Secret, schema, {'endpoint': GEMINI_HOST}


def load_gemini_key():
    for schema_name in ('local.hri_xiangqi.Gemini', 'local.hri_caro.Gemini'):
        with suppress(Exception):
            secret, schema, attrs = _store() if schema_name == 'local.hri_xiangqi.Gemini' else _store(schema_name)
            # The desktop Secret Service is shared by normal terminals and VS Code Snap.
            service = secret.Service.get_sync(secret.ServiceFlags.NONE, None)
            value = service.lookup_sync(schema, attrs, None)
            if value:
                text = value.get_text()
                if text:
                    return text
    for var in ('GEMINI_API_KEY', 'GOOGLE_API_KEY'):
        env_key = os.environ.get(var, '').strip()
        if env_key and not env_key.startswith('sk-'):
            return env_key
    return ''


def save_gemini_key(key):
    secret, schema, attrs = _store()
    if not key or any(c.isspace() for c in key) or key.startswith('sk-'):
        raise SystemExit('Hãy nhập khóa Gemini của Google.')
    service = secret.Service.get_sync(secret.ServiceFlags.LOAD_COLLECTIONS, None)
    collection = secret.Collection.for_alias_sync(service, secret.COLLECTION_DEFAULT,
                                                   secret.CollectionFlags.NONE, None)
    if not collection or collection.get_object_path().endswith('/session'):
        raise SystemExit('Chưa có kho khóa đăng nhập lâu dài.')
    value = secret.Value.new(key, -1, 'text/plain')
    if not service.store_sync(schema, attrs, collection.get_object_path(),
                              'Mây · Google Gemini API', value, None):
        raise SystemExit('Không lưu được khóa.')
    matches = collection.search_sync(schema, attrs, secret.SearchFlags.NONE, None)
    if not matches or load_gemini_key() != key:
        raise SystemExit('Không xác minh được khóa trong kho đăng nhập.')
    print('Đã lưu và đọc lại khóa Gemini từ kho đăng nhập Ubuntu.')


if __name__ == '__main__':
    save_gemini_key(getpass.getpass('Khóa Google Gemini (ẩn khi nhập): ').strip())
