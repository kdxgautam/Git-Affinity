"""Provider-independent document builders (M2): sections, v1 and v1-ki builders, subset."""

from git_affinity.documents.builder import BUILDER_VERSION, RepositoryContent, build_documents
from git_affinity.documents.holdout import (
    HOLDOUT_BUILDER_VERSION,
    build_holdout_documents,
    leakage_score,
)
from git_affinity.documents.sections import Section, classify_heading, split_sections
from git_affinity.documents.subset import SubsetCandidate, SubsetMember, select_subset

__all__ = [
    "BUILDER_VERSION",
    "HOLDOUT_BUILDER_VERSION",
    "RepositoryContent",
    "Section",
    "SubsetCandidate",
    "SubsetMember",
    "build_documents",
    "build_holdout_documents",
    "classify_heading",
    "leakage_score",
    "select_subset",
    "split_sections",
]
