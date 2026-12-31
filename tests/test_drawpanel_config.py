import json
import tempfile
import unittest
from pathlib import Path

from ballontranslator.utils.config import DrawPanelConfig, ProgramConfig, json_dump_program_config
from ballontranslator.utils.imgproc_utils import QwenPadding


class DrawPanelConfigTest(unittest.TestCase):
    def load_config(self, payload: dict) -> ProgramConfig:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps(payload), encoding='utf-8')
            return ProgramConfig.load(str(path))

    def test_old_drawing_settings_use_defaults_independently_of_run(self) -> None:
        config = self.load_config({
            'module': {'inpainter': 'LLMInpaint', 'inpaint_llm_id': 'codex'},
            'drawpanel': {'pentool_width': 12.5, 'magicwand_tolerance': 77},
        })
        drawing = config.drawpanel
        self.assertEqual(drawing.inpainter, 'lama_large_512px')
        self.assertEqual(drawing.inpaint_llm_id, '')
        self.assertEqual(drawing.inpaint_llm_model, '')
        self.assertEqual(drawing.inpaint_prompt_override, '')
        self.assertTrue(drawing.rectool_use_mask)
        self.assertEqual(drawing.qwen_padding, QwenPadding(2.5, 64, 256))
        self.assertEqual(drawing.selection_shape, 'rectangle')
        self.assertEqual(drawing.pentool_width, 12.5)
        self.assertEqual(drawing.magicwand_tolerance, 77)
        self.assertEqual(config.module.inpainter, 'LLMInpaint')
        self.assertEqual(config.module.inpaint_llm_id, 'codex')

    def test_named_balloon_style_and_auto_text_survive_restart(self) -> None:
        from ballontranslator.utils.speech_bubble import SpeechBubble, STYLE_FIELDS
        config = ProgramConfig()
        self.assertFalse(config.drawpanel.bubble_auto_text)
        b = SpeechBubble('speech_thought', 10, 20, 90, 70, 20, 100, curve=25, fill='#efefef')
        style = {k: getattr(b, k) for k in STYLE_FIELDS}
        config.drawpanel.bubble_styles['Álom'] = style
        skew = dict(style, kind='speech_rect', corners=((0, 0), (1, 0), (.9, .8), (0, 1)))
        config.drawpanel.bubble_styles['Ferde'] = skew
        config.drawpanel.bubble_auto_text = True
        saved = json.loads(json_dump_program_config(config))
        del saved['drawpanel']['bubble_styles']['Álom']['corners']
        saved['drawpanel']['bubble_styles']['Invalid corners'] = dict(style, corners=[[1, 1]])
        saved['drawpanel']['bubble_styles']['broken'] = dict(style, curve=101)
        with self.assertLogs('BallonTranslator', level='WARNING'):
            loaded = self.load_config(saved)
        self.assertEqual(loaded.drawpanel.bubble_styles, {'Álom': style, 'Ferde': skew, 'Invalid corners': style})
        self.assertTrue(loaded.drawpanel.bubble_auto_text)

    def test_qwen_padding_round_trip_and_legacy_pixel_setting(self) -> None:
        with self.assertLogs('BallonTranslator', level='WARNING'):
            config = self.load_config({'drawpanel': {'qwen_brush_margin': 384}})
        self.assertEqual(config.drawpanel.qwen_padding, QwenPadding())
        config.drawpanel.qwen_padding = QwenPadding(3.1, 12, 768)
        saved = json.loads(json_dump_program_config(config))
        self.assertNotIn('qwen_brush_margin', saved['drawpanel'])
        self.assertEqual(self.load_config(saved).drawpanel.qwen_padding, config.drawpanel.qwen_padding)

    def test_bad_qwen_settings_recover_independently(self) -> None:
        for raw, expected in (
            (None, QwenPadding()),
            ({'ratio': True, 'minimum': -1, 'maximum': 888}, QwenPadding(maximum=888)),
            ({'ratio': 3.3, 'minimum': 120, 'maximum': 80}, QwenPadding(3.3, 64, 80)),
            ({'ratio': 3.3, 'minimum': 0, 'typo': 3}, QwenPadding(3.3, 0, 256)),
        ):
            with self.subTest(raw=raw), self.assertLogs('BallonTranslator', level='WARNING'):
                draw = self.load_config({'drawpanel': {'qwen_padding': raw, 'pentool_width': 17}}).drawpanel
            self.assertEqual(draw.qwen_padding, expected)
            self.assertEqual(draw.pentool_width, 17)

    def test_draw_inpainter_settings_and_raw_prompt_survive_restart(self) -> None:
        settings = {
            'inpainter': 'LLMInpaint',
            'inpaint_llm_id': 'codex',
            'inpaint_llm_model': 'gpt-image-2',
            'inpaint_prompt_override': '\n  Remove only the marked lettering.\n\n ',
            'rectool_use_mask': False,
            'selection_shape': 'polygon',
        }
        config = self.load_config({
            'module': {'inpainter': 'lama_mpe', 'inpaint_llm_id': 'openai'},
            'drawpanel': settings,
        })
        saved = json.loads(json_dump_program_config(config))
        self.assertEqual({key: saved['drawpanel'][key] for key in settings}, settings)
        restarted = self.load_config(saved)
        self.assertEqual({key: getattr(restarted.drawpanel, key) for key in settings}, settings)
        self.assertEqual(restarted.module.inpainter, 'lama_mpe')
        self.assertEqual(restarted.module.inpaint_llm_id, 'openai')

    def test_malformed_fields_default_independently_and_preserve_other_settings(self) -> None:
        settings = {
            'inpainter': 'LLMInpaint', 'inpaint_llm_id': 'codex',
            'inpaint_llm_model': 'chosen-model', 'inpaint_prompt_override': ' Keep this prompt. ',
            'pentool_width': 12.5,
        }
        for field in ('inpainter', 'inpaint_llm_id', 'inpaint_llm_model', 'inpaint_prompt_override'):
            for invalid in (None, True, 42, {}, []):
                with self.subTest(field=field, invalid=invalid), self.assertLogs('BallonTranslator', level='WARNING'):
                    loaded = self.load_config({'drawpanel': {**settings, field: invalid}}).drawpanel
                expected = {**settings, field: 'lama_large_512px' if field == 'inpainter' else ''}
                self.assertEqual({key: getattr(loaded, key) for key in settings}, expected)

    def test_blank_inpainter_defaults_and_whitespace_prompt_is_preserved(self) -> None:
        for name in ('', ' \t\n'):
            with self.subTest(name=name), self.assertLogs('BallonTranslator', level='WARNING'):
                drawing = DrawPanelConfig(inpainter=name, inpaint_prompt_override=' \n\t ')
            self.assertEqual(drawing.inpainter, 'lama_large_512px')
            self.assertEqual(drawing.inpaint_prompt_override, ' \n\t ')
        # Module membership belongs to lazy registry validation, not config loading.
        self.assertEqual(DrawPanelConfig(inpainter='custom-inpainter').inpainter, 'custom-inpainter')

    def test_invalid_use_mask_defaults_without_losing_other_settings(self) -> None:
        for value in (None, 0, 'false', [], {}):
            with self.subTest(value=value), self.assertLogs('BallonTranslator', level='WARNING'):
                drawing = self.load_config({'drawpanel': {
                    'rectool_use_mask': value, 'pentool_width': 12.5,
                }}).drawpanel
            self.assertTrue(drawing.rectool_use_mask)
            self.assertEqual(drawing.pentool_width, 12.5)

    def test_rectangle_mask_morph_radius_loads_and_clamps(self) -> None:
        self.assertEqual(
            DrawPanelConfig(
                rectool_method=2,
                recttool_dilate_ksize=-25,
            ).recttool_dilate_ksize,
            -25,
        )
        with self.assertLogs('BallonTranslator', level='WARNING'):
            below = DrawPanelConfig(
                rectool_method=2,
                recttool_dilate_ksize=-26,
            )
        with self.assertLogs('BallonTranslator', level='WARNING'):
            above = DrawPanelConfig(recttool_dilate_ksize=101)
        with self.assertLogs('BallonTranslator', level='WARNING'):
            malformed = DrawPanelConfig(
                recttool_dilate_ksize='bad',
                pentool_width=12.5,
            )

        self.assertEqual(below.recttool_dilate_ksize, -25)
        self.assertEqual(above.recttool_dilate_ksize, 100)
        self.assertEqual(malformed.recttool_dilate_ksize, 2)
        self.assertEqual(malformed.pentool_width, 12.5)
        with self.assertLogs('BallonTranslator', level='WARNING'):
            other_method = DrawPanelConfig(
                rectool_method=1,
                recttool_dilate_ksize=-10,
            )
        self.assertEqual(other_method.recttool_dilate_ksize, 0)

    def test_selection_shapes_load_independently_and_invalid_shapes_warn(self) -> None:
        for shape in ('rectangle', 'lasso', 'polygon'):
            self.assertEqual(self.load_config({'drawpanel': {'selection_shape': shape}}).drawpanel.selection_shape, shape)
        for invalid in (None, True, 42, [], {}, 'unknown'):
            with self.subTest(invalid=invalid), self.assertLogs('BallonTranslator', level='WARNING'):
                drawing = self.load_config({'drawpanel': {'selection_shape': invalid, 'recttool_dilate_ksize': 12}}).drawpanel
            self.assertEqual(drawing.selection_shape, 'rectangle')
            self.assertEqual(drawing.recttool_dilate_ksize, 12)


if __name__ == '__main__':
    unittest.main()
