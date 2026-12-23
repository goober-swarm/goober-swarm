"""GitHub Projects v2 queue parsing and status updates."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import project_board  # noqa: E402


class FakeGH:
    def __init__(self):
        self.calls = []
        self.mutation_item_id = "item-11"

    @staticmethod
    def content(number, repository="goober-swarm/goober-swarm", labels=("goober",)):
        return {
            "number": number,
            "title": f"Issue {number}",
            "url": f"https://github.com/goober-swarm/goober-swarm/issues/{number}",
            "state": "OPEN",
            "updatedAt": "2026-12-22T00:00:00Z",
            "repository": {"nameWithOwner": repository},
            "labels": {"nodes": [{"name": label} for label in labels]},
        }

    def graphql(self, query, variables):
        self.calls.append((query, dict(variables)))
        if "mutation" in query:
            return True, {"data": {"updateProjectV2ItemFieldValue": {
                "projectV2Item": {"id": self.mutation_item_id}
            }}}
        page = variables["after"]
        project = {
            "id": "project-3",
            "viewerCanUpdate": True,
            "fields": {"nodes": [{
                "id": "field-status",
                "name": "Status",
                "options": [{"id": "ready-id", "name": "Ready"},
                           {"id": "progress-id", "name": "In progress"}],
            }]} if page is None else {"nodes": []},
            "items": {"nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}},
        }
        if page is None:
            project["items"] = {
                "nodes": [
                    {"id": "item-11", "content": self.content(11, labels=("goober", "team-x")),
                     "fieldValues": {"nodes": [{"name": "Ready", "field": {"id": "field-status"}}]}},
                    {"id": "foreign", "content": self.content(99, repository="other/repo"),
                     "fieldValues": {"nodes": []}},
                    {"id": "pull-request", "content": {"title": "PR #14"}, "fieldValues": {"nodes": []}},
                ],
                "pageInfo": {"hasNextPage": True, "endCursor": "cursor-1"},
            }
        else:
            project["items"] = {
                "nodes": [{"id": "item-12", "content": self.content(12, labels=("prospect",)),
                           "fieldValues": {"nodes": [{"name": "In progress", "field": {"id": "field-status"}}]}}],
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            }
        return True, {"data": {"organization": {"projectV2": project}}}


class ProjectBoardTests(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGH()
        self.board = project_board.ProjectBoard(self.gh)

    def test_load_paginates_and_maps_only_issues_in_the_configured_repository(self):
        items = self.board.load()
        self.assertEqual(set(items), {11, 12})
        self.assertEqual((items[11].id, items[11].status, items[11].labels),
                         ("item-11", "Ready", ("goober", "team-x")))
        self.assertEqual((items[12].status, items[12].labels), ("In progress", ("prospect",)))
        self.assertEqual([call[1]["after"] for call in self.gh.calls], [None, "cursor-1"])
        self.assertEqual(self.board.project_id, "project-3")
        self.assertTrue(self.board.viewer_can_update)
        self.assertEqual(self.board.status_options["Ready"], "ready-id")

    def test_load_queries_items_in_board_position_order(self):
        expected = "items(first: 100, after: $after, orderBy: {field: POSITION, direction: ASC})"
        self.board.load()
        self.assertEqual(len(self.gh.calls), 2)
        self.assertTrue(all(expected in query for query, _ in self.gh.calls))

    def test_load_preserves_github_board_order_across_pages(self):
        """Returned dict iteration follows the mocked GitHub sequence, not issue number order."""
        class OrderedGH(FakeGH):
            def graphql(self, query, variables):
                self.calls.append((query, dict(variables)))
                numbers, end_cursor = ([96, 51, 104], "cursor-order-1") if variables["after"] is None \
                    else ([99, 98], None)
                project = {
                    "id": "project-3",
                    "viewerCanUpdate": True,
                    "fields": {"nodes": [{
                        "id": "field-status",
                        "name": "Status",
                        "options": [{"id": "ready-id", "name": "Ready"},
                                    {"id": "progress-id", "name": "In progress"}],
                    }]},
                    "items": {
                        "nodes": [
                            {"id": f"item-{n}", "content": self.content(n),
                             "fieldValues": {"nodes": [{"name": "Ready", "field": {"id": "field-status"}}]}}
                            for n in numbers
                        ],
                        "pageInfo": {"hasNextPage": end_cursor is not None, "endCursor": end_cursor},
                    },
                }
                return True, {"data": {"organization": {"projectV2": project}}}

        gh = OrderedGH()
        items = project_board.ProjectBoard(gh).load()
        self.assertEqual(list(items), [96, 51, 104, 99, 98])
        self.assertEqual([call[1]["after"] for call in gh.calls], [None, "cursor-order-1"])
        expected = "items(first: 100, after: $after, orderBy: {field: POSITION, direction: ASC})"
        self.assertTrue(all(expected in query for query, _ in gh.calls))

    def test_move_updates_cached_status_only_after_successful_mutation(self):
        self.board.load()
        self.assertTrue(self.board.move(11, "In progress"))
        self.assertEqual(self.board.items[11].status, "In progress")
        self.gh.mutation_item_id = "unexpected-item"
        self.assertFalse(self.board.move(11, "Ready"))
        self.assertEqual(self.board.items[11].status, "In progress")
        calls_before_unknown = len(self.gh.calls)
        self.assertFalse(self.board.move(11, "Unknown"))
        self.assertEqual(len(self.gh.calls), calls_before_unknown)


    def test_multi_repository_items_keep_identity_and_status_updates_target_the_right_item(self):
        class MultiRepoGH(FakeGH):
            def graphql(self, query, variables):
                self.calls.append((query, dict(variables)))
                if "mutation" in query:
                    return True, {"data": {"updateProjectV2ItemFieldValue": {
                        "projectV2Item": {"id": self.mutation_item_id}
                    }}}
                project = {
                    "id": "project-3",
                    "fields": {"nodes": [{
                        "id": "field-status", "name": "Status",
                        "options": [{"id": "ready-id", "name": "Ready"},
                                    {"id": "progress-id", "name": "In progress"}],
                    }]},
                    "items": {"nodes": [
                        {"id": "self-item", "content": self.content(11, repository="goober-swarm/goober-swarm"),
                         "fieldValues": {"nodes": [{"name": "Ready", "field": {"id": "field-status"}}]}},
                        {"id": "other-item", "content": self.content(11, repository="other/repo"),
                         "fieldValues": {"nodes": [{"name": "Ready", "field": {"id": "field-status"}}]}},
                    ], "pageInfo": {"hasNextPage": False, "endCursor": None}},
                }
                return True, {"data": {"organization": {"projectV2": project}}}

        gh = MultiRepoGH()
        board = project_board.ProjectBoard(gh, repos=["goober-swarm/goober-swarm", "other/repo"])
        items = board.load()
        self.assertEqual(set(items), {("goober-swarm/goober-swarm", 11), ("other/repo", 11)})
        self.assertEqual(items[("other/repo", 11)].repo, "other/repo")
        gh.mutation_item_id = "other-item"
        self.assertTrue(board.move(11, "In progress", "other/repo"))
        self.assertEqual(items[("other/repo", 11)].status, "In progress")
        self.assertEqual(items[("goober-swarm/goober-swarm", 11)].status, "Ready")

    def test_a_user_owned_project_falls_back_from_organization_to_user(self):
        """#238: organization(login:) returns null for a user account; user(login:) is tried next."""
        class UserOwnedGH(FakeGH):
            def __init__(self):
                super().__init__()
                self.roots = []

            def graphql(self, query, variables):
                self.roots.append("user" if "user(login:" in query else "organization")
                self.calls.append((query, dict(variables)))
                if "mutation" in query:
                    return True, {"data": {"updateProjectV2ItemFieldValue": {
                        "projectV2Item": {"id": self.mutation_item_id}}}}
                project = {
                    "id": "project-7",
                    "viewerCanUpdate": True,
                    "fields": {"nodes": [{
                        "id": "field-status", "name": "Status",
                        "options": [{"id": "todo-id", "name": "Todo"},
                                    {"id": "doing-id", "name": "Doing"}],
                    }]},
                    "items": {"nodes": [
                        {"id": "item-11", "content": self.content(11),
                         "fieldValues": {"nodes": [{"name": "Todo", "field": {"id": "field-status"}}]}},
                    ], "pageInfo": {"hasNextPage": False, "endCursor": None}},
                }
                if "organization(login:" in query:
                    return True, {"data": {"organization": None}}   # a user login has no organization
                return True, {"data": {"user": {"projectV2": project}}}

        gh = UserOwnedGH()
        board = project_board.ProjectBoard(gh, owner="alice", number=7)
        items = board.load()
        self.assertEqual(gh.roots, ["organization", "user"])   # the org root is tried first
        self.assertEqual(set(items), {11})
        self.assertEqual(board.project_id, "project-7")
        self.assertEqual(board.status_options, {"Todo": "todo-id", "Doing": "doing-id"})
        self.assertTrue(board.move(11, "Doing"))
        self.assertEqual(items[11].status, "Doing")

    def test_an_organization_owned_project_never_queries_the_user_root(self):
        self.board.load()
        self.assertTrue(self.gh.calls)
        self.assertTrue(all("organization(login:" in query and "user(login:" not in query
                            for query, _ in self.gh.calls))


if __name__ == "__main__":
    unittest.main()
