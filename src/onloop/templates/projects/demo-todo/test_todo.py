import unittest

import todo


class TodoTest(unittest.TestCase):
    def setUp(self):
        todo.reset()

    def test_add_and_list(self):
        todo.add("write the spike")
        self.assertEqual([t["title"] for t in todo.list_tasks()], ["write the spike"])

    def test_new_task_is_not_done(self):
        todo.add("a")
        self.assertFalse(todo.list_tasks()[0]["done"])

    def test_complete_marks_task_done(self):
        todo.add("a")
        b = todo.add("b")
        todo.complete(b)
        self.assertEqual([t["done"] for t in todo.list_tasks()], [False, True])

    def test_complete_unknown_id_raises_keyerror(self):
        todo.add("a")
        with self.assertRaises(KeyError):
            todo.complete(99)


if __name__ == "__main__":
    unittest.main()
