"""Read private node YAML without silently replacing data or coercing secrets."""
import yaml


_TEXT_FIELDS = {
    'psk', 'password', 'username', 'uuid', 'token', 'auth-str', 'obfs-password',
    'private-key', 'public-key', 'pre-shared-key', 'short-id',
}


class _GistLoader(yaml.SafeLoader):
    def compose_mapping_node(self, anchor):
        mapping = super().compose_mapping_node(anchor)
        # Check explicit keys before PyYAML flattens << defaults into this map.
        seen = set()
        for index, (key, value) in enumerate(mapping.value):
            if not isinstance(key, yaml.ScalarNode):
                raise yaml.YAMLError('Expected a scalar configuration key')
            name = '<<' if key.tag == 'tag:yaml.org,2002:merge' else self.construct_object(key)
            if name in seen:
                raise yaml.YAMLError('Duplicate configuration key')
            seen.add(name)
            if name in _TEXT_FIELDS and isinstance(value, yaml.ScalarNode) and value.value:
                # Copy just this occurrence: the same anchor may have a typed use elsewhere.
                mapping.value[index] = (key, yaml.ScalarNode('tag:yaml.org,2002:str', value.value))
        return mapping


def load_gist_yaml(text):
    return yaml.load(text, Loader=_GistLoader)
