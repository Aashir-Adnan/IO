from sqlalchemy import inspect

from tests.conftest import requires_db


@requires_db
def test_face_tables_exist_with_128_dim_vectors(engine):
    insp = inspect(engine)
    for t in ("face_settings", "face_folders", "face_clusters", "face_files",
              "faces", "face_exclusions"):
        assert t in insp.get_table_names(), t
    cols = {c["name"]: c for c in insp.get_columns("faces")}
    assert cols["embedding"]["type"].dim == 128
    assert {"file_id", "x", "y", "w", "h", "score", "crop_path", "cluster_id", "locked"} <= set(cols)
    fks = {fk["constrained_columns"][0]: fk["options"].get("ondelete")
           for fk in insp.get_foreign_keys("faces")}
    assert fks["file_id"] == "CASCADE" and fks["cluster_id"] == "SET NULL"
