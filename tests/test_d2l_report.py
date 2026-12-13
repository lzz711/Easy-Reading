import unittest
from scripts.report_d2l import summarize


def item(answerable,score,kind,cited=0,supported=0,claims=0):
    return {'answerable':answerable,'ai_correctness':score,'ai_raw_correctness':score,'ai_response_kind':kind,
            'cited_claims':cited,'supported_cited_claims':supported,'claims_count':claims,
            'system_status':'unverified','elapsed_seconds':1,'generation_calls':1}


class EvaluationDenominatorTests(unittest.TestCase):
    def test_answerable_and_negative_denominators_remain_separate(self):
        result=summarize([item(True,2,'answer'),item(True,0,'refusal'),
                          item(False,2,'refusal'),item(False,1,'answer')])
        self.assertEqual(result['fully_correct_n'],2)
        self.assertEqual(result['ai_fully_correct_rate'],.5)
        self.assertEqual(result['answerable_n'],2)
        self.assertEqual(result['ai_false_refusal_rate'],.5)
        self.assertEqual(result['ai_unanswerable_answer_rate'],.5)
        self.assertIsNone(result['human_correctness_rate'])

    def test_citation_support_is_claim_weighted_and_absence_is_not_zero(self):
        result=summarize([item(True,2,'answer',1,1,1),item(True,2,'answer',3,1,4)])
        self.assertEqual(result['ai_citation_support_rate'],.5)
        self.assertEqual(result['citation_coverage_rate'],4/5)
        self.assertIsNone(summarize([item(True,2,'answer')])['ai_citation_support_rate'])

    def test_system_failures_are_not_dropped_from_total(self):
        failure=item(True,0,'unclear');failure['system_status']='model_error'
        result=summarize([item(True,2,'answer'),failure])
        self.assertEqual(result['n'],2)
        self.assertEqual(result['ai_fully_correct_rate'],.5)
        self.assertEqual(result['model_error_n'],1)


if __name__=='__main__':unittest.main()
