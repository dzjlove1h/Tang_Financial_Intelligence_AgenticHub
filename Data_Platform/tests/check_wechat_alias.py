"""Local WeChat card evidence must not turn a headline collision into a destructive merge."""

import hashlib
import json
import unittest
from datetime import UTC, datetime
from io import BytesIO
from unittest.mock import Mock, patch

from scripts.wechat_card import card_proof, matches_link
from scripts.wechat_identity import resolve
from scripts.wechat_reconcile import _archived_author, bind_card, corroborates

LINK = dict(
    account="本地",
    accountId="gh_fixture",
    title="周报",
    publishedAt="2026-12-09",
    url="https://mp.weixin.qq.com/s?__biz=ABC&mid=32&idx=1&sn=foo",
)
COVER = "https://mmbiz.qpic.cn/mmbiz_png/zyxwvutsrqponmlkjihgf/0"
STAMP = datetime(2026, 12, 9, 7, 35, 43, tzinfo=UTC)
ROW = dict(
    display_name="本地",
    external_account_id=None,
    title="周报",
    published_at=STAMP,
    layout=True,
    cover=COVER,
    external_content_id="old",
    source_url="https://mp.weixin.qq.com/s/old",
)
DETAIL = dict(
    account="本地",
    collector_account_id=LINK["accountId"],
    title="周报",
    published_at=STAMP.replace(second=0).isoformat(),
    published_precision="minute",
    article_id="ABC:32:1",
    article_url=LINK["url"],
    public_text="内容",
)


class CardTest(unittest.TestCase):
    def setUp(self):
        self.detail = dict(
            ItemIndex=1,
            Title=LINK["title"],
            ContentUrl=LINK["url"],
            send_time=int(STAMP.timestamp()),
            CoverImgUrl=COVER[:-1] + "640?x=1",
        )
        group = dict(BaseInfo={"AppMsgId": 32}, DetailInfo=[self.detail])
        self.profile = dict(
            AccountInfo=dict(UserName=LINK["accountId"], NickName=LINK["account"]),
            MsgList=dict(Msg=[dict(AppMsg=group)]),
        )
        self.proof = card_proof(LINK, self.profile)
        self.assertTrue(self.proof)

    def test_full_edition_needs_publisher_signed_link_time_and_cover(self):
        self.assertTrue(corroborates(ROW, LINK, self.proof, DETAIL))
        for key, value in (
            ("external_account_id", "other"),
            ("title", "別的"),
            ("cover", COVER + "x"),
            ("published_at", STAMP.replace(second=3)),
        ):
            self.assertFalse(corroborates({**ROW, key: value}, LINK, self.proof, DETAIL))
        self.assertFalse(
            corroborates(
                ROW,
                LINK,
                self.proof,
                {**DETAIL, "published_at": STAMP.replace(minute=36).isoformat()},
            )
        )
        self.assertFalse(matches_link(self.proof, {**LINK, "url": LINK["url"] + "&sn=x"}))
        self.detail["is_private"] = True
        self.assertIsNone(card_proof(LINK, self.profile))

    def test_placeholder_requires_complete_verified_observation(self):
        row = dict(ROW, layout=False, precision="minute", empty=True, cover=None)
        self.assertTrue(corroborates(row, LINK, self.proof, DETAIL))
        self.assertFalse(corroborates(dict(row, empty=False), LINK, self.proof, DETAIL))
        for alt in (
            dict(public_text=" "),
            dict(published_precision="day"),
            dict(collector_account_id="other"),
            dict(article_id="other"),
        ):
            self.assertFalse(corroborates(row, LINK, self.proof, {**DETAIL, **alt}))

    @patch("scripts.wechat_reconcile.object_store.client")
    def test_hashed_archive_rejects_corruption_and_other_author(self, client):
        for uid, corrupt, expected in (
            (LINK["accountId"], False, True),
            ("other", False, False),
            (LINK["accountId"], True, False),
        ):
            obs = dict(
                DETAIL,
                article_url=ROW["source_url"],
                collector_account_id=uid,
                published_at=STAMP.isoformat(),
            )
            data = json.dumps(dict(article_id="old", observations=dict(weixinmp=obs))).encode()
            sha = hashlib.sha256(data).hexdigest()
            client.return_value.get_object.return_value = {
                "Body": BytesIO(data + (b" " if corrupt else b""))
            }
            self.assertEqual(
                _archived_author(
                    dict(ROW, sha256=sha, object_key=f"x/raw-{sha}.json"), LINK["accountId"]
                ),
                expected,
            )

    def test_two_candidates_never_merge(self):
        cur = Mock()
        cur.fetchall.return_value = [ROW, ROW]
        with self.assertRaisesRegex(ValueError, "ambiguous_article_identity"):
            bind_card(cur, "source", LINK, self.proof, DETAIL)
        self.assertEqual(cur.execute.call_count, 1)

    def test_alias_cannot_override_a_different_article_or_minute(self):
        cur = Mock()
        row = dict(ROW, status="active", body_erased_at=None, visible=True, mapped=True, id="one")
        cur.fetchall.return_value = [
            row,
            dict(row, id="two", external_content_id=DETAIL["article_id"], mapped=False),
        ]
        with self.assertRaisesRegex(ValueError, "ambiguous_article_identity"):
            resolve(cur, "source", DETAIL, verified=True)
        cur.fetchall.return_value = [row]
        with self.assertRaisesRegex(ValueError, "article_publication_mismatch"):
            resolve(
                cur,
                "source",
                dict(DETAIL, published_at=STAMP.replace(minute=1).isoformat()),
                verified=True,
            )
