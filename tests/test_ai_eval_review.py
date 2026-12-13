import copy
import unittest

from educator.eval_lab import label_warning, question, select_cases
from scripts.grade_d2l import validate_grades


class AIReviewBoundaryTests(unittest.TestCase):
    def test_ai_review_is_explicit_and_not_human_approval(self):
        case={'split':'test','annotation_status':'ai_reviewed','id':'T01'}
        with self.assertRaises(ValueError):select_cases([case],'test')
        self.assertEqual(select_cases([case],'test',allow_ai_reviewed=True),[case])
        with self.assertRaises(ValueError):select_cases([case],'test',allow_draft=True,allow_ai_reviewed=True)
        self.assertIn('AI',label_warning([case]))

    def test_book_scope_is_not_hardcoded(self):
        self.assertIn('《新书》',question({'book_title':'新书','chapter_title':'本节','question':'问题'}))
        self.assertIn('《国富论》',question({'chapter_title':'本节','question':'问题'}))

    def test_judge_must_cover_all_items_points_and_citations(self):
        payload={'required_points':['a'],'responses':[{'item_id':'x','claims':[{'evidence_ids':['e1']}]}]}
        row={'item_id':'x','correctness':2,'response_kind':'answer','point_checks':[{'index':0,'met':True,'reason':'a'}],
             'claim_checks':[{'index':0,'supported_in_section':True,'supported_by_citation':True,'reason':'e1 supports'}],
             'rationale':'ok','reference_issue':'','error_tags':[]}
        self.assertEqual(len(validate_grades({'ratings':[row]},payload)),1)
        for field in ['point_checks','claim_checks']:
            invalid=copy.deepcopy(row);invalid[field]=[]
            with self.assertRaises(ValueError):validate_grades({'ratings':[invalid]},payload)
        invalid=copy.deepcopy(row);invalid['claim_checks'][0]['supported_by_citation']=None
        with self.assertRaises(ValueError):validate_grades({'ratings':[invalid]},payload)

    def test_uncited_claim_does_not_get_citation_support(self):
        payload={'required_points':['a'],'responses':[{'item_id':'x','claims':[{'evidence_ids':[]}]}]}
        row={'item_id':'x','correctness':2,'response_kind':'answer','point_checks':[{'index':0,'met':True,'reason':'a'}],
             'claim_checks':[{'index':0,'supported_in_section':True,'supported_by_citation':True,'reason':'uncited'}],
             'rationale':'ok','reference_issue':'','error_tags':[]}
        with self.assertRaises(ValueError):validate_grades({'ratings':[row]},payload)
        row['claim_checks'][0]['supported_by_citation']=None
        self.assertEqual(len(validate_grades({'ratings':[row]},payload)),1)


if __name__=='__main__':unittest.main()
