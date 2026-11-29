import gen_activation_matrix as gen


def test_committed_page_equals_generated():
    assert gen.PAGE.read_bytes().decode("utf-8").replace("\r\n", "\n") == gen.build(), "run: python tools/gen_activation_matrix.py --write"
