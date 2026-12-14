python early:
    def parse_fixture_interaction(lexer):
        lexer.expect_eol()
        return {}
    def execute_fixture_interaction(parsed):
        renpy.call_screen("fixture")
    # 在场景解析前注册固定交互点，避免独立编译生成不同的存档语句标识。
    renpy.register_statement("gameqa fixture",
        parse=parse_fixture_interaction, execute=execute_fixture_interaction,
        label=lambda parsed: "gameqa_fixture_interaction", force_begin_rollback=True)
