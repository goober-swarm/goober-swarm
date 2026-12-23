"""GitHub Projects v2 client for the swarm's Project task queue: organization- or user-owned (#238)."""
from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass
class Item:
    id: str
    issue: int
    title: str
    url: str
    state: str
    labels: Tuple[str, ...]
    status: str
    updated_at: str
    repo: str = ""


class ProjectBoard:
    def __init__(self, gh, owner="goober-swarm", number=3, repo="goober-swarm/goober-swarm", repos=None):
        self.gh = gh
        self.owner = owner
        self.number = number
        # Backwards-compatible single-repository mode; multi-repo mode is always explicit.
        self.repos = {str(value).strip().lower() for value in (repos if repos is not None else [repo])}
        self.repo = repo
        self.multi_repo = repos is not None
        self.project_id: Optional[str] = None
        self.viewer_can_update: Optional[bool] = None
        self.status_field_id: Optional[str] = None
        self.status_options: Dict[str, str] = {}
        self.items: Dict[object, Item] = {}

    def _graphql(self, query, variables):
        ok, result = self.gh.graphql(query, variables)
        if not ok:
            raise RuntimeError(result)
        if not isinstance(result, dict):
            raise RuntimeError("GitHub GraphQL returned an invalid response")
        if result.get("errors"):
            raise RuntimeError(result["errors"])
        return result.get("data", result)

    def load(self) -> Dict[object, Item]:
        # __OWNER__ is the GraphQL root field: organization(login:) first, then user(login:) for a user-owned
        # Project (#238). Both take the same $owner variable, so the selection below is shared.
        query = """
        query($owner: String!, $number: Int!, $after: String) {
          __OWNER__(login: $owner) {
            projectV2(number: $number) {
              id
              viewerCanUpdate
              fields(first: 100) {
                nodes {
                  ... on ProjectV2SingleSelectField {
                    id
                    name
                    options { id name }
                  }
                }
              }
              items(first: 100, after: $after, orderBy: {field: POSITION, direction: ASC}) {
                nodes {
                  id
                  content {
                    ... on Issue {
                      number
                      title
                      url
                      state
                      updatedAt
                      repository { nameWithOwner }
                      labels(first: 100) { nodes { name } }
                    }
                  }
                  fieldValues(first: 100) {
                    nodes {
                      ... on ProjectV2ItemFieldSingleSelectValue {
                        name
                        field {
                          ... on ProjectV2SingleSelectField { id }
                        }
                      }
                    }
                  }
                }
                pageInfo { hasNextPage endCursor }
              }
            }
          }
        }
        """
        variables = {"owner": self.owner, "number": self.number, "after": None}
        parsed_items: Dict[object, Item] = {}
        project_id = None
        status_field_id = None
        status_options: Dict[str, str] = {}
        first_page = True

        owner_type = "organization"
        while True:
            data = self._graphql(query.replace("__OWNER__", owner_type), variables)
            owner = data.get(owner_type) or {}
            project = owner.get("projectV2")
            if not isinstance(project, dict) and first_page and owner_type == "organization":
                owner_type = "user"   # a Project owned by a user account, not an organization (#238)
                continue
            if not isinstance(project, dict):
                raise RuntimeError(f"GitHub ProjectV2 {self.owner}/{self.number} was not found")
            if first_page:
                project_id = project.get("id")
                self.viewer_can_update = project.get("viewerCanUpdate")
                fields = (project.get("fields") or {}).get("nodes") or []
                for field in fields:
                    if field.get("name") == "Status" and "options" in field:
                        if status_field_id is not None:
                            raise RuntimeError("GitHub ProjectV2 has more than one single-select Status field")
                        status_field_id = field.get("id")
                        status_options = {option["name"]: option["id"] for option in field["options"]}
                if not project_id:
                    raise RuntimeError("GitHub ProjectV2 response did not include a project id")
                if not status_field_id:
                    raise RuntimeError("GitHub ProjectV2 does not have a single-select Status field")
                first_page = False

            items_connection = project.get("items") or {}
            for node in items_connection.get("nodes") or []:
                content = node.get("content")
                if not isinstance(content, dict) or "number" not in content:
                    continue
                repository = content.get("repository") or {}
                repo_name = (repository.get("nameWithOwner") or "").strip().lower()
                if not repo_name or repo_name not in self.repos:
                    continue
                number = content["number"]
                key = (repo_name, number) if self.multi_repo else number
                selected_status = ""
                values = (node.get("fieldValues") or {}).get("nodes") or []
                for field_value in values:
                    field = field_value.get("field") or {}
                    if field.get("id") == status_field_id:
                        selected_status = field_value.get("name", "")
                        break
                labels = (content.get("labels") or {}).get("nodes") or []
                parsed_items[key] = Item(
                    id=node["id"],
                    issue=number,
                    title=content.get("title", ""),
                    url=content.get("url", ""),
                    state=content.get("state", ""),
                    labels=tuple(label["name"] for label in labels if label.get("name") is not None),
                    status=selected_status,
                    updated_at=content.get("updatedAt", ""),
                    repo=repo_name,
                )

            page_info = items_connection.get("pageInfo") or {}
            if not page_info.get("hasNextPage"):
                break
            cursor = page_info.get("endCursor")
            if not cursor:
                raise RuntimeError("GitHub ProjectV2 pagination did not return an end cursor")
            variables["after"] = cursor

        self.project_id = project_id
        self.status_field_id = status_field_id
        self.status_options = status_options
        self.items = parsed_items
        return self.items

    def move(self, issue: int, status: str, repo: str = "") -> bool:
        if self.project_id is None:
            self.load()
        key = (repo.strip().lower(), issue) if self.multi_repo else issue
        item = self.items.get(key)
        option_id = self.status_options.get(status)
        if item is None or option_id is None or self.project_id is None or self.status_field_id is None:
            return False
        query = """
        mutation($projectId: ID!, $itemId: ID!, $fieldId: ID!, $optionId: String!) {
          updateProjectV2ItemFieldValue(input: {
            projectId: $projectId
            itemId: $itemId
            fieldId: $fieldId
            value: { singleSelectOptionId: $optionId }
          }) {
            projectV2Item { id }
          }
        }
        """
        try:
            data = self._graphql(query, {
                "projectId": self.project_id,
                "itemId": item.id,
                "fieldId": self.status_field_id,
                "optionId": option_id,
            })
        except RuntimeError:
            return False
        mutation = data.get("updateProjectV2ItemFieldValue") or {}
        updated = mutation.get("projectV2Item") or {}
        if updated.get("id") != item.id:
            return False
        item.status = status
        return True
