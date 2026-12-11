"""The foldable JSON tree of the Kea configuration panels."""

import html
import json
import re
from html.parser import HTMLParser

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from netbox_dhcp_kea_plugin.ui.json_tree import json_tree

CONFIG = {
    "Dhcp4": {
        "valid-lifetime": 3600,
        "interfaces-config": {"interfaces": ["*"]},
        "subnet4": [
            {"id": 1, "subnet": "192.0.2.0/26", "evaluate-additional-classes": ["wlc-a"], "pools": []},
            {"id": 2, "subnet": "192.0.2.64/26", "option-data": [{"name": "routers", "data": "192.0.2.65"}]},
        ],
        "client-classes": [{"name": "wlc-a", "test": "substring(option[60].hex,0,13) == 'Access Point '"}],
        "authoritative": True,
        "comment": None,
    }
}


class TreeText(HTMLParser):
    """The text an opened tree reads as: everything but the hints shown while folded."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if self.skip or (tag == "span" and ("class", "kea-json-folded") in attrs):
            self.skip += tag == "span"

    def handle_endtag(self, tag):
        if self.skip and tag == "span":
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def tree_text(markup):
    parser = TreeText()
    parser.feed(markup)
    return "".join(parser.parts)


def test_the_opened_tree_reads_as_the_same_json():
    assert json.loads(tree_text(json_tree(CONFIG))) == CONFIG


def test_keys_and_values_are_escaped():
    markup = json_tree({"<b>key</b>": "<script>alert(1)</script>"})

    assert "<script>" not in markup
    assert "<b>" not in markup
    assert json.loads(tree_text(markup)) == {"<b>key</b>": "<script>alert(1)</script>"}


def test_levels_from_open_depth_on_start_folded():
    everything = json_tree(CONFIG)
    top_two = json_tree(CONFIG, open_depth=2)

    assert "<details>" not in everything
    # The outer object and Dhcp4 open; subnet4, client-classes and interfaces-config folded
    assert top_two.count("<details open>") == 2
    assert top_two.count("<details>") > 0


def test_a_folded_object_shows_what_identifies_it():
    markup = json_tree(CONFIG, open_depth=2)
    folded = re.findall(r'<span class="kea-json-folded">(.*?) … (\d+) (\w+)', markup)
    labels = {html.unescape(re.sub(r"<[^>]+>", "", label)).strip() for label, _count, _noun in folded}

    assert '"subnet": "192.0.2.0/26"' in labels
    assert '"name": "wlc-a"' in labels


def test_a_short_list_of_plain_values_stays_on_one_line():
    markup = json_tree({"interfaces": ["eth0", "eth1"]})

    assert markup.count("<details") == 1
    assert '<span class="kea-json-string">&quot;eth0&quot;</span>, ' in markup


@pytest.mark.django_db
class TestServerConfigTab:
    @pytest.fixture
    def page(self, client, dhcp_server):
        client.force_login(get_user_model().objects.create_superuser(username="json-tree", password="x"))
        url = reverse("plugins:netbox_dhcp_kea_plugin:dhcpserver_kea_config", kwargs={"pk": dhcp_server.pk})
        return client.get(url).content.decode()

    def test_the_tab_has_fold_buttons_and_a_tree(self, page):
        assert 'id="kea-config-tree"' in page
        assert 'data-kea-json-fold="open"' in page
        assert 'data-kea-json-fold="close"' in page

    def test_copy_carries_the_whole_config(self, page, dhcp_server):
        from utilities.templatetags.builtins.filters import render_json

        copied = re.search(r'data-clipboard-text="([^"]*)"', page).group(1)

        assert html.unescape(copied) == render_json(dhcp_server.to_kea_dict())
