import unittest

from neuronews.speech import spoken


class SpokenTest(unittest.TestCase):
    def test_units_after_numbers(self):
        self.assertEqual(spoken("a 50 ms window at 250Hz and 1 ms later"), "a 50 milliseconds window at 250 hertz and 1 millisecond later")
        self.assertEqual(spoken("10 mm, 5 µV and 2.5 dB at 3 T"), "10 millimeters, 5 microvolts and 2.5 decibels at 3 tesla")
        self.assertEqual(spoken("the ms and the T cells"), "the ms and the T cells")

    def test_acronyms_spelled_unless_said_as_words(self):
        self.assertEqual(spoken("MEG and hpMEG beat SNR limits"), "M E G and H P M E G beat S N R limits")
        self.assertEqual(spoken("fMRI, iEEG and BOLD signals in PET"), "F M R I, I E E G and BOLD signals in PET")
        self.assertEqual(spoken("Phase II of Study IV"), "Phase II of Study IV")

    def test_latin_abbreviations_and_symbols(self):
        self.assertEqual(spoken("Smith et al. found, e.g., p < 0.05"), "Smith and colleagues found, for example, p less than 0.05")
        self.assertEqual(spoken("i.e. ~5 ± 1 with a 95% CI"), "that is, about 5 plus or minus 1 with a 95 percent confidence interval")


if __name__ == "__main__":
    unittest.main()
